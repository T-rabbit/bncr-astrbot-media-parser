"""共享进程中的 Python 层误写防护，不是恶意本机代码沙箱。

仅约束当前上下文触发的 Python 文件系统审计事件及进程启动事件。
不能约束原生扩展、未发出审计事件的底层调用（例如既有描述符的
os.write）、符号链接检查后的并发替换，或其他上下文中 BNCR 自身的写入。
不要把外部可写描述符交给插件；对不可信代码应另用独立进程和系统隔离。
不会更改环境变量、工作目录、全局 HOME、tempfile.tempdir 或字节码策略。
"""

from contextlib import contextmanager
from contextvars import ContextVar
import functools
import inspect
import os
from pathlib import Path
import sys
import tempfile


# 重载模块仍复用同一上下文与审计钩子，避免不可卸载的钩子重复安装。
_STATE_KEY = "_bncr_runtime_scope_state"
_state = getattr(sys, _STATE_KEY, None)
if _state is None:
    _state = {"root": ContextVar("bncr_plugin_root", default=None)}
    setattr(sys, _STATE_KEY, _state)
_root = _state["root"]
if "trusted_process" not in _state:
    _state["trusted_process"] = ContextVar("bncr_verified_process", default=None)
_trusted_process = _state["trusted_process"]


def current_plugin_root():
    """供受控工具桥查询作用域；不改变全局进程环境。"""
    return _root.get()


@contextmanager
def _verified_process(executable, arguments, cwd, environment):
    """仅为预校验的一次Popen授权，不能放开shell或其他进程API。"""
    if _root.get() is None:
        raise PermissionError("受控工具只能在插件作用域内启动")
    token = _trusted_process.set((str(executable), tuple(arguments), str(cwd), dict(environment)))
    try:
        yield
    finally:
        _trusted_process.reset(token)


def _deny():
    raise PermissionError("插件作用域禁止写入数据根目录之外或启动外部进程")


def _path(value, dir_fd=None):
    if dir_fd not in (None, -1):
        # 审计事件中的描述符无法跨平台可靠核验，因此保守拒绝。
        _deny()
    if isinstance(value, int):
        # 对 chmod/truncate 等接受描述符的操作同样保守拒绝。
        _deny()
    try:
        return Path(os.fsdecode(os.fspath(value))).resolve()
    except (TypeError, ValueError, OSError, RuntimeError):
        _deny()


def _check(value, dir_fd=None):
    root = _root.get()
    path = _path(value, dir_fd)
    if not path.is_relative_to(root):
        _deny()
    return path


def _audit(event, args):
    if _root.get() is None:
        return
    if event == "subprocess.Popen":
        permit = _trusted_process.get()
        if permit is None:
            _deny()
        executable, arguments, cwd, environment = args
        actual = (str(executable), tuple(arguments), str(cwd), environment)
        if actual != permit:
            _deny()
        return
    if event == "open":
        path, mode, flags = args
        # 已校验的媒体工具可丢弃输出到空设备，不允许借此打开其他目录外文件。
        if _trusted_process.get() is not None and str(path) == "/dev/null":
            return
        write_flags = (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
                       | os.O_APPEND | getattr(os, "O_TMPFILE", 0))
        if (flags & write_flags) or (mode and any(c in mode for c in "wax+")):
            _check(path)
    elif event in {"os.remove", "os.rmdir", "os.mkdir"}:
        _check(args[0], args[-1])
    elif event in {"os.rename", "os.link"}:
        _check(args[0], args[2])
        _check(args[1], args[3])
    elif event == "os.symlink":
        source, destination, dir_fd = args
        destination = _check(destination, dir_fd)
        source = Path(os.fsdecode(os.fspath(source)))
        _check(source if source.is_absolute() else destination.parent / source)
    elif event in {"os.chmod", "os.chown", "os.utime"}:
        _check(args[0], args[-1])
    elif event in {"os.truncate", "os.setxattr", "os.removexattr"}:
        _check(args[0])
    elif event in {"subprocess.Popen", "os.system", "os.posix_spawn",
                   "os.exec", "os.fork", "os.forkpty", "os.startfile",
                   "os.startfile/2", "os.chdir", "os.fchdir", "os.putenv",
                   "os.unsetenv"}:
        # 共享进程不能通过启动工具、切换目录或改环境绕开边界。
        _deny()


def _wrap_tempfile(original):
    signature = inspect.signature(original)

    @functools.wraps(original)
    def scoped(*args, **kwargs):
        root = _root.get()
        if root is None:
            return original(*args, **kwargs)
        bound = signature.bind_partial(*args, **kwargs)
        directory = bound.arguments.get("dir")
        if directory is None:
            directory = root / "tmp"
            directory.mkdir(exist_ok=True)
            # tempfile 要求前后缀和目录的字节/字符串类型一致。
            if any(isinstance(bound.arguments.get(key), bytes)
                   for key in ("prefix", "suffix")):
                directory = os.fsencode(directory)
            else:
                directory = str(directory)
            bound.arguments["dir"] = directory
        else:
            _check(directory)
        return original(*bound.args, **bound.kwargs)

    scoped.__signature__ = signature
    return scoped


def _wrap_tempdir(original, binary=False):
    @functools.wraps(original)
    def scoped():
        root = _root.get()
        if root is None:
            return original()
        directory = root / "tmp"
        directory.mkdir(exist_ok=True)
        return os.fsencode(directory) if binary else str(directory)

    scoped.__signature__ = inspect.signature(original)
    return scoped


def _wrap_dirfd(original):
    try:
        signature = inspect.signature(original)
    except (TypeError, ValueError):
        # 无法绑定的内建签名由系统审计事件负责检查。
        return original

    @functools.wraps(original)
    def scoped(*args, **kwargs):
        if _root.get() is not None:
            bound = signature.bind_partial(*args, **kwargs)
            if any(bound.arguments.get(name) not in (None, -1)
                   for name in ("dir_fd", "src_dir_fd", "dst_dir_fd")):
                _deny()
        return original(*args, **kwargs)

    scoped.__signature__ = signature
    return scoped


if not _state.get("installed"):
    sys.addaudithook(_audit)
    # os.open 的审计事件不携带 dir_fd；为所有相关文件变更入口补充
    # 保持签名的薄包装，避免相对路径基准无法验证时误许写入。
    for _name in ("open", "remove", "unlink", "rmdir", "mkdir", "rename",
                  "replace", "link", "symlink", "chmod", "chown", "utime",
                  "mkfifo", "mknod"):
        if hasattr(os, _name):
            setattr(os, _name, _wrap_dirfd(getattr(os, _name)))
    for _name in ("mkstemp", "mkdtemp", "NamedTemporaryFile",
                  "TemporaryDirectory", "TemporaryFile"):
        setattr(tempfile, _name, _wrap_tempfile(getattr(tempfile, _name)))
    tempfile.gettempdir = _wrap_tempdir(tempfile.gettempdir)
    tempfile.gettempdirb = _wrap_tempdir(tempfile.gettempdirb, binary=True)
    _state["installed"] = True


@contextmanager
def plugin_scope(root):
    """将当前上下文的写入限制到显式数据根；任务及 to_thread 自动继承。

    根目录可以预先创建；首次进入时也可由宿主在作用域外创建。
    嵌套作用域不能扩大当前边界。退出只恢复当前上下文，已创建的异步
    任务保留其继承的边界。普通新线程不自动继承，需显式复制上下文。
    """
    directory = Path(root).resolve()
    if _root.get() is not None:
        _check(directory)
    directory.mkdir(parents=True, exist_ok=True)
    token = _root.set(directory)
    try:
        yield directory
    finally:
        _root.reset(token)

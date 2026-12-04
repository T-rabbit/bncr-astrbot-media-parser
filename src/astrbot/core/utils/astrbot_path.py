"""由宿主显式配置的独立数据目录，禁止隐式写入当前目录。"""

from pathlib import Path

_data_path: Path | None = None


def configure(data_dir: str | Path) -> None:
    """设置独立兼容数据根目录，配置目录只能位于其内部。"""
    global _data_path
    path = Path(data_dir).expanduser().resolve()
    if path == Path(path.anchor):
        raise ValueError("不能将文件系统根目录作为兼容数据目录")
    path.mkdir(parents=True, exist_ok=True)
    (path / "config").mkdir(exist_ok=True)
    _data_path = path


def get_astrbot_data_path() -> str:
    """取得已显式设置的数据目录。"""
    if _data_path is None:
        raise RuntimeError("宿主必须先调用 astrbot.configure(data_dir)")
    return str(_data_path)


def get_astrbot_config_path() -> str:
    """取得兼容层专属配置目录。"""
    return str(Path(get_astrbot_data_path()) / "config")

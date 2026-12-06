/**
 * @author local
 * @name python-runtime-guard
 * @team 本地插件
 * @version 1.0.0
 * @description 命中媒体解析规则前检测 127.0.0.1:9999；若 Bncr2python 掉线则单飞自动拉起并等待恢复后再放行给 python.ts。
 * @rule (?:https?://[^\s]+|^AstrBot兼容状态$|^\[(?:卡片消息|QQ小程序)\]|^\[CQ:json|^\s*\{[\s\S]*"(?:meta|ark_data)")
 * @admin false
 * @disable false
 * @public false
 * @service false
 * @priority 100000
 * @classification ["Service"]
 */
'use strict';

const fs = require('fs');
const net = require('net');
const { spawn } = require('child_process');

const PORT1 = 9999;
const PORT2 = 999;
const PYTHON_BIN = '/usr/bin/python3.11';
const ENTRY_SCRIPT = '/bncr/src/__init__.py';
const COOLDOWN_MS = 30000;
const WAIT_READY_MS = 12000;

const storage = sysMethod.SystemStorage || (sysMethod.SystemStorage = {});
const guardState = storage['python-runtime-guard'] || (storage['python-runtime-guard'] = {
  inflight: null,
  lastSpawnAt: 0,
  recoverCount: 0,
});

function probePort(port, timeoutMs = 250) {
  return new Promise(resolve => {
    const socket = net.createConnection({ host: '127.0.0.1', port });
    let settled = false;
    const finish = ok => {
      if (settled) return;
      settled = true;
      try { socket.destroy(); } catch (_) {}
      resolve(ok);
    };
    socket.setTimeout(timeoutMs);
    socket.once('connect', () => finish(true));
    socket.once('timeout', () => finish(false));
    socket.once('error', () => finish(false));
  });
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function hasLivePythonLoaderProcess() {
  try {
    for (const entry of fs.readdirSync('/proc')) {
      if (!/^\d+$/.test(entry)) continue;
      try {
        const raw = fs.readFileSync(`/proc/${entry}/cmdline`, 'utf8');
        if (raw.includes('/bncr/src/__init__.py') || raw.includes('Bncr - python')) {
          return Number(entry);
        }
      } catch (_) {}
    }
  } catch (_) {}
  return 0;
}

async function waitForPort(port, maxMs) {
  const deadline = Date.now() + maxMs;
  while (Date.now() < deadline) {
    if (await probePort(port, 250)) return true;
    await sleep(300);
  }
  return false;
}

async function ensurePythonRuntime() {
  if (await probePort(PORT1, 250)) return true;

  const existingPid = hasLivePythonLoaderProcess();
  if (existingPid > 0) {
    console.log(`[python-runtime-guard] 检测到已有 Bncr-python 进程(PID ${existingPid})正在启动，等待 ${PORT1} 就绪...`);
    const ready = await waitForPort(PORT1, WAIT_READY_MS);
    if (ready) await sleep(800);
    return ready;
  }

  const now = Date.now();
  if (now - guardState.lastSpawnAt < COOLDOWN_MS) {
    console.warn(`[python-runtime-guard] 距上次拉起不足 ${COOLDOWN_MS / 1000}s，跳过重复拉起。`);
    return await waitForPort(PORT1, 3000);
  }

  if (!fs.existsSync(PYTHON_BIN) || !fs.existsSync(ENTRY_SCRIPT)) {
    console.error('[python-runtime-guard] 缺少 python3.11 或 /bncr/src/__init__.py，无法拉起。');
    return false;
  }

  guardState.lastSpawnAt = now;
  guardState.recoverCount += 1;
  console.warn(`[python-runtime-guard] 检测到 127.0.0.1:${PORT1} 掉线，正在自动拉起 Bncr2python（第 ${guardState.recoverCount} 次）...`);

  const proc = spawn(PYTHON_BIN, ['-u', ENTRY_SCRIPT], {
    env: {
      ...process.env,
      BNCR_PYTHON_PORT1: String(PORT1),
      BNCR_PYTHON_PORT2: String(PORT2),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  if (proc.stdout) proc.stdout.pipe(process.stdout);
  if (proc.stderr) proc.stderr.pipe(process.stderr);
  proc.on('error', err => {
    console.error('[python-runtime-guard] 子进程启动异常：', err && err.code ? err.code : 'unknown');
  });

  const ready = await waitForPort(PORT1, WAIT_READY_MS);
  if (ready) {
    // 预留给 XJJ/python.ts 的 reconnecting-websocket 完成重连握手。
    await sleep(1000);
    console.log(`[python-runtime-guard] 127.0.0.1:${PORT1} 已恢复监听（PID ${proc.pid}），继续放行消息。`);
  } else {
    console.error(`[python-runtime-guard] 等待 ${PORT1} 监听超时。`);
  }
  return ready;
}

module.exports = async () => {
  try {
    if (await probePort(PORT1, 250)) return 'next';
    if (!guardState.inflight) {
      guardState.inflight = ensurePythonRuntime().finally(() => {
        guardState.inflight = null;
      });
    }
    await guardState.inflight;
  } catch (err) {
    console.error('[python-runtime-guard] 检测异常：', err && err.name ? err.name : 'Error');
  }
  return 'next';
};

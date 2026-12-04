#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MuseBridge 常驻控制面板后台（零命令行参数）。

启动后常驻 127.0.0.1:18612：
  - 托管 Muse2API(18610) 与 MuseBridge(18611) 的启动/停止/重启
  - 提供 HTML 控制界面 http://127.0.0.1:18612/
关闭浏览器页面不会停止后台；重新打开页面即可继续操控与退出。
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.json"
HTML_PATH = ROOT / "control.html"
LOG_DIR = ROOT / "temp"
LOG_DIR.mkdir(parents=True, exist_ok=True)

# ---- 面板与服务的参数都写在这里，启动时无需任何命令行参数 -------------------
PANEL_PORT = 18612
MUSE_DEFAULT_PORT = 18610
BRIDGE_DEFAULT_PORT = 18611
MUSE_START_WAIT_SEC = 90
BRIDGE_START_WAIT_SEC = 25
STOP_WAIT_SEC = 12
LOG_TAIL_LINES = 120


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


CFG = load_config()
API_BASE = str(CFG.get("API_BASE_URL") or f"http://127.0.0.1:{MUSE_DEFAULT_PORT}")
MUSE_PORT = int(urlparse(API_BASE).port or MUSE_DEFAULT_PORT)
BRIDGE_PORT = int(CFG.get("BRIDGE_PORT") or BRIDGE_DEFAULT_PORT)
OUTPUT_DIR = Path(str(CFG.get("OUTPUT_DIR") or (ROOT / "output"))).resolve()
PY = ROOT / ".venv" / "Scripts" / "python.exe"
BRIDGE_SCRIPT = ROOT / "muse_bridge.py"
MUSE_HOME_CFG = str(CFG.get("MUSE2API_HOME") or "")

STARTED_AT = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
_HANDLES: dict[str, object] = {}
_SERVICE_PROCS: dict[str, subprocess.Popen] = {}
_LOCK = threading.RLock()
_SUBSCRIBERS: set[queue.Queue] = set()
_LAST_STATUS: dict = {}
_LAST_LOG_SIZE: dict[str, int] = {}
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def publish(kind: str, data: object) -> None:
    """事件推送：只在状态/日志真正变化时通知已订阅的页面。"""
    with _LOCK:
        subscribers = list(_SUBSCRIBERS)
    if not subscribers:
        return
    payload = f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
    for q in subscribers:
        try:
            q.put_nowait(payload)
        except queue.Full:
            pass


def port_open(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.6)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


class _MibTcpRowOwnerPid(ctypes.Structure):
    _fields_ = [
        ("dwState", wintypes.DWORD),
        ("dwLocalAddr", wintypes.DWORD),
        ("dwLocalPort", wintypes.DWORD),
        ("dwRemoteAddr", wintypes.DWORD),
        ("dwRemotePort", wintypes.DWORD),
        ("dwOwningPid", wintypes.DWORD),
    ]


def pids_on_port(port: int) -> set[int]:
    """用 Windows API 直接查监听 PID：不启动 netstat，不闪 cmd 窗口。

    面板是 pythonw 无控制台进程，任何 subprocess 都会弹 cmd 窗；状态页每
    2 秒刷一次，netstat 就会反复弹。这里改用 iphlpapi，零子进程。
    """
    pids: set[int] = set()
    try:
        api = ctypes.windll.iphlpapi.GetExtendedTcpTable
        size = wintypes.DWORD(0)
        # TCP_TABLE_OWNER_PID_ALL = 5, AF_INET = 2
        rc = api(None, ctypes.byref(size), False, 2, 5, 0)
        if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
            return pids
        buf = (ctypes.c_byte * size.value)()
        if api(buf, ctypes.byref(size), False, 2, 5, 0) != 0:
            return pids
        count = struct.unpack_from("<I", buf, 0)[0]
        row_size = ctypes.sizeof(_MibTcpRowOwnerPid)
        for i in range(count):
            row = _MibTcpRowOwnerPid.from_buffer_copy(buf, 4 + i * row_size)
            # MIB_TCP_STATE_LISTEN = 2；端口在结构里是网络字节序
            if row.dwState == 2 and socket.ntohs(row.dwLocalPort & 0xFFFF) == port:
                pids.add(int(row.dwOwningPid))
    except Exception:
        return set()
    return pids


def find_muse_home() -> Path | None:
    candidates: list[Path] = []
    if MUSE_HOME_CFG:
        candidates.append(Path(MUSE_HOME_CFG))
    if os.environ.get("MUSE2API_HOME"):
        candidates.append(Path(os.environ["MUSE2API_HOME"]))
    candidates += [ROOT / "muse2api", ROOT / "Muse2API", ROOT.parent / "muse2api", ROOT.parent / "Muse2API"]
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        base = Path(f"{drive}:\\")
        for name in ("muse2api", "Muse2API", "muse2api-windows"):
            candidates.append(base / name)
    candidates += [Path.home() / "muse2api", Path.home() / "Muse2API"]
    seen: set[str] = set()
    for c in candidates:
        try:
            full = c.resolve()
        except Exception:
            continue
        key = str(full).lower()
        if key in seen:
            continue
        seen.add(key)
        if (full / "start.ps1").is_file() and (full / "app.py").is_file():
            return full
    return None


def _log_handle(name: str):
    path = LOG_DIR / f"{name}.log"
    handle = _HANDLES.get(name)
    if handle is None or getattr(handle, "closed", True):
        handle = path.open("a", encoding="utf-8", buffering=1)
        _HANDLES[name] = handle
    return handle


def _wait_port(port: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_open(port):
            return True
        time.sleep(0.7)
    return False


def start_muse() -> tuple[bool, str]:
    if port_open(MUSE_PORT):
        return True, f"Muse2API 已在 {MUSE_PORT} 运行"
    home = find_muse_home()
    if not home:
        return False, "未找到 Muse2API 目录（需同时含 start.ps1 与 app.py）"
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(home / "start.ps1")],
            cwd=str(home), stdout=_log_handle("muse2api"), stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        return False, f"启动 Muse2API 失败：{exc}"
    ok = _wait_port(MUSE_PORT, MUSE_START_WAIT_SEC)
    return ok, (f"Muse2API 已就绪（{home}）" if ok else "Muse2API 启动超时，请查看 temp/muse2api.log")


def start_bridge() -> tuple[bool, str]:
    if port_open(BRIDGE_PORT):
        return True, f"MuseBridge 已在 {BRIDGE_PORT} 运行"
    if not PY.is_file():
        return False, "缺少虚拟环境，请先运行 install.ps1"
    if not BRIDGE_SCRIPT.is_file():
        return False, "缺少 muse_bridge.py"
    try:
        proc = subprocess.Popen(
            [str(PY), str(BRIDGE_SCRIPT)], cwd=str(ROOT),
            stdout=_log_handle("muse_bridge"), stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        _SERVICE_PROCS["bridge"] = proc
        threading.Thread(target=_watch_service_proc, args=("bridge", proc), daemon=True).start()
    except Exception as exc:
        return False, f"启动 MuseBridge 失败：{exc}"
    ok = _wait_port(BRIDGE_PORT, BRIDGE_START_WAIT_SEC)
    return ok, ("MuseBridge 已就绪" if ok else "MuseBridge 启动超时，请查看 temp/muse_bridge.log")


def stop_port(port: int, label: str) -> str:
    pids = pids_on_port(port)
    if not pids:
        return f"{label} 未运行"
    killed = []
    for pid in pids:
        try:
            r = subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, text=True, encoding="gbk",
                               errors="ignore", timeout=15,
                               creationflags=CREATE_NO_WINDOW)
            killed.append(f"{pid}:" + ("ok" if r.returncode == 0 else "fail"))
        except Exception as exc:
            killed.append(f"{pid}:{exc}")
    deadline = time.monotonic() + STOP_WAIT_SEC
    while time.monotonic() < deadline and port_open(port):
        time.sleep(0.5)
    return f"{label} 已停止（PID {', '.join(killed)}）"


def status(push: bool = True) -> dict:
    global _LAST_STATUS
    muse_pids = sorted(pids_on_port(MUSE_PORT))
    bridge_pids = sorted(pids_on_port(BRIDGE_PORT))
    snapshot = {
        "panel": {"running": True, "port": PANEL_PORT, "since": STARTED_AT},
        "muse2api": {"running": bool(muse_pids), "port": MUSE_PORT, "pids": muse_pids},
        "bridge": {"running": bool(bridge_pids), "port": BRIDGE_PORT, "pids": bridge_pids},
        "autoWriteSkill": bool(CFG.get("AUTO_WRITE_SKILL", True)),
        "outputDir": str(OUTPUT_DIR),
        "mcpUrl": f"http://127.0.0.1:{BRIDGE_PORT}/mcp",
        "updated": datetime.now().strftime("%H:%M:%S"),
    }
    compare = dict(snapshot)
    compare.pop("updated", None)
    if push and compare != _LAST_STATUS:
        _LAST_STATUS = compare
        publish("status", snapshot)
    return snapshot


def log_tail(name: str, push: bool = True) -> str:
    global _LAST_LOG_SIZE
    path = LOG_DIR / f"{name}.log"
    if not path.is_file():
        text = "（暂无日志）"
        size = -1
    else:
        try:
            size = path.stat().st_size
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            text = "\n".join(lines[-LOG_TAIL_LINES:])
        except Exception:
            text, size = "（日志读取失败）", -2
    if push and size != _LAST_LOG_SIZE.get(name):
        _LAST_LOG_SIZE[name] = size
        publish("logs", {"name": name, "text": text})
    return text


def _watch_service_proc(name: str, proc: subprocess.Popen) -> None:
    """子进程退出是事件：立刻推送状态变化，不需要轮询。"""
    try:
        proc.wait()
    finally:
        with _LOCK:
            if _SERVICE_PROCS.get(name) is proc:
                _SERVICE_PROCS.pop(name, None)
        status()


def watch_logs_forever() -> None:
    """用 Windows 目录变更事件盯日志，只有文件真变了才推送。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.ReadDirectoryChangesW.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID, wintypes.LPVOID,
    ]
    invalid = wintypes.HANDLE(-1).value
    while True:
        handle = kernel32.CreateFileW(
            str(LOG_DIR), 0x0001, 0x0007, None, 3, 0x02000000, None
        )
        if not handle or handle == invalid:
            time.sleep(5)
            continue
        try:
            buf = ctypes.create_string_buffer(8192)
            returned = wintypes.DWORD()
            # FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_FILE_NAME | CREATION
            kernel32.ReadDirectoryChangesW(handle, buf, len(buf), True, 0x00000113,
                                           ctypes.byref(returned), None, None)
        except Exception:
            pass
        finally:
            kernel32.CloseHandle(handle)
        for name in ("bridge", "muse2api"):
            log_tail(name)


def sse_stream(handler: "Handler") -> None:
    """SSE：页面订阅一次，后续只收后端推送的事件。"""
    q: queue.Queue = queue.Queue(maxsize=32)
    with _LOCK:
        _SUBSCRIBERS.add(q)

    def chunk(payload: bytes) -> None:
        handler.wfile.write(f"{len(payload):X}\r\n".encode("ascii") + payload + b"\r\n")
        handler.wfile.flush()

    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Connection", "keep-alive")
        handler.send_header("Transfer-Encoding", "chunked")
        handler.end_headers()
        payload = ("event: status\ndata: "
                   + json.dumps(status(push=False), ensure_ascii=False) + "\n\n").encode("utf-8")
        chunk(payload)
        for name in ("bridge", "muse2api"):
            chunk(("event: logs\ndata: " + json.dumps(
                {"name": name, "text": log_tail(name, push=False)}, ensure_ascii=False
            ) + "\n\n").encode("utf-8"))
        while True:
            try:
                chunk(q.get(timeout=25))
            except queue.Empty:
                chunk(b": keep-alive\n\n")
    except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
        pass
    finally:
        with _LOCK:
            _SUBSCRIBERS.discard(q)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        return

    def _send(self, body: bytes, ctype: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: object, status: int = 200) -> None:
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            if not HTML_PATH.is_file():
                self._send("缺少 control.html".encode("utf-8"), "text/plain; charset=utf-8", 500)
                return
            self._send(HTML_PATH.read_bytes(), "text/html; charset=utf-8")
        elif path == "/health":
            self._json({"ok": True})
        elif path == "/api/events":
            sse_stream(self)
        elif path == "/api/status":
            self._json(status(push=False))
        elif path == "/api/logs":
            name = parse_qs(parsed.query).get("name", ["bridge"])[0]
            if name not in ("bridge", "muse2api"):
                name = "bridge"
            self._json({"name": name, "text": log_tail(name)})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        with _LOCK:
            if path == "/api/start":
                a, am = start_muse()
                b, bm = start_bridge()
                status()
                self._json({"ok": a and b, "muse": am, "bridge": bm})
            elif path == "/api/stop":
                am = stop_port(MUSE_PORT, "Muse2API")
                bm = stop_port(BRIDGE_PORT, "MuseBridge")
                status()
                self._json({"ok": True, "muse": am, "bridge": bm})
            elif path == "/api/restart":
                am = stop_port(MUSE_PORT, "Muse2API")
                bm = stop_port(BRIDGE_PORT, "MuseBridge")
                a, am2 = start_muse()
                b, bm2 = start_bridge()
                status()
                self._json({"ok": a and b, "muse": am + "；" + am2, "bridge": bm + "；" + bm2})
            elif path == "/api/open-output":
                try:
                    os.startfile(str(OUTPUT_DIR))  # noqa: S606  Windows 资源管理器
                    self._json({"ok": True})
                except Exception as exc:
                    self._json({"ok": False, "error": str(exc)})
            elif path == "/api/quit-panel":
                self._json({"ok": True, "note": "面板后台已退出，两个服务保持运行"})
                threading.Timer(0.4, lambda: os._exit(0)).start()
            elif path == "/api/shutdown-all":
                am = stop_port(MUSE_PORT, "Muse2API")
                bm = stop_port(BRIDGE_PORT, "MuseBridge")
                self._json({"ok": True, "muse": am, "bridge": bm, "note": "面板后台即将退出"})
                threading.Timer(0.4, lambda: os._exit(0)).start()
            else:
                self._json({"error": "not found"}, 404)


def main() -> None:
    print(f"MuseBridge 控制面板：http://127.0.0.1:{PANEL_PORT}/", flush=True)
    print(f"输出目录：{OUTPUT_DIR}", flush=True)
    # 事件源：日志目录变更 + 子进程退出；没有定时轮询，也不会启动 netstat。
    threading.Thread(target=watch_logs_forever, daemon=True).start()
    status()
    server = ThreadingHTTPServer(("127.0.0.1", PANEL_PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""NetOps Studio 服务控制器：start / stop / restart / status / foreground。

设计目标：
- 后台启动（Windows 用 pythonw 无窗口，Linux 用 nohup 风格分离进程）。
- PID 文件与日志文件统一管理，避免"关掉窗口服务就停"。
- 所有输出统一 UTF-8；Windows 控制台自动切换代码页。
- 停止时先发 terminate，超时再 kill，避免残留占用端口。
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
PID_FILE = DATA_DIR / "netops.pid"
LOG_FILE = DATA_DIR / "logs" / "server.log"
HOST = os.environ.get("NETOPS_HOST", "127.0.0.1")
PORT = int(os.environ.get("NETOPS_PORT", "8700"))
HEALTH_URL = f"http://{HOST}:{PORT}/health"

#: H5 RDP 网关（Node/guacamole-lite）与主后端分开进程管理
GATEWAY_DIR = PROJECT_ROOT / "backend" / "rdp-gateway"
GATEWAY_PID_FILE = DATA_DIR / "rdp-gateway.pid"
GATEWAY_LOG_FILE = DATA_DIR / "logs" / "rdp-gateway.log"
GATEWAY_PORT = int(os.environ.get("NETOPS_RDP_GATEWAY_PORT", "8789"))
GATEWAY_KEY_FILE = DATA_DIR / "rdp_gateway.key"

DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE.parent.mkdir(parents=True, exist_ok=True)


def configure_console() -> None:
    """统一 UTF-8 输出，避免 Windows 控制台中文乱码。"""
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.SetConsoleOutputCP(65001)
            kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def find_python() -> Path:
    """优先使用项目虚拟环境的解释器。"""
    venv = PROJECT_ROOT / "backend" / ".venv" / "Scripts"
    if sys.platform == "win32":
        candidate = venv / "python.exe"
    else:
        candidate = PROJECT_ROOT / "backend" / ".venv" / "bin" / "python"
    if candidate.exists():
        return candidate
    return Path(sys.executable)


def find_port_listener_pid(port: int) -> int | None:
    """通过监听端口定位真实服务进程 PID（venv 的 pythonw 是启动器，需取子进程）。"""
    try:
        if sys.platform == "win32":
            out = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True, timeout=5, check=False,
            ).stdout
            for line in out.splitlines():
                if f":{port}" in line and "LISTENING" in line.upper():
                    parts = line.split()
                    return int(parts[-1])
        else:
            out = subprocess.run(
                ["ss", "-ltnp"], capture_output=True, text=True, timeout=5, check=False,
            ).stdout
            import re
            match = re.search(rf":{port}\b.*pid=(\d+)", out)
            if match:
                return int(match.group(1))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def find_listener_pid() -> int | None:
    return find_port_listener_pid(PORT)


def read_pid(pid_file: Path = PID_FILE) -> int | None:
    if not pid_file.exists():
        return None
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
    except (ValueError, OSError):
        return None
    return pid if pid > 0 else None


def write_pid(pid: int, pid_file: Path = PID_FILE) -> None:
    pid_file.write_text(str(pid), encoding="ascii")


def clear_pid(pid_file: Path = PID_FILE) -> None:
    try:
        pid_file.unlink()
    except FileNotFoundError:
        pass


def rotate_log(path: Path, backup_count: int = 2) -> None:
    """启动前归档旧日志：log -> log.1 -> log.2，避免历史报错干扰本次排查。"""
    try:
        if not path.exists():
            return
        for i in range(backup_count, 0, -1):
            src = path if i == 1 else Path(f"{path}.{i - 1}")
            dst = Path(f"{path}.{i}")
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.replace(dst)
    except OSError as exc:
        print(f"[警告] 归档日志失败: {path} ({exc})")


def find_node() -> str | None:
    """定位 Node.js 可执行文件。"""
    candidate = shutil.which("node")
    if candidate:
        return candidate
    if sys.platform == "win32":
        for path in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs" / "node.exe",
        ):
            if path.exists():
                return str(path)
    return None


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def gateway_running() -> bool:
    return port_open(GATEWAY_PORT)


def kill_pid(pid: int, label: str) -> bool:
    """终止指定 PID 进程并等待退出。"""
    if not is_process_alive(pid):
        return True
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        print(f"[警告] 终止{label}进程时出错: {exc}")
        return False
    for _ in range(20):
        if not is_process_alive(pid):
            return True
        time.sleep(0.2)
    return not is_process_alive(pid)


def start_gateway() -> bool:
    if gateway_running():
        pid = read_pid(GATEWAY_PID_FILE) or find_port_listener_pid(GATEWAY_PORT)
        print(f"[提示] H5 RDP 网关已在运行: ws://127.0.0.1:{GATEWAY_PORT} (PID: {pid or '未知'})")
        return True
    node = find_node()
    if not node:
        print("[警告] 未找到 Node.js，跳过 H5 RDP 网关启动（H5 远程桌面将不可用）")
        return False
    server_js = GATEWAY_DIR / "server.js"
    if not server_js.exists():
        print(f"[警告] 未找到网关入口 {server_js}，跳过启动")
        return False
    # 后端 lifespan 会在启动时生成共享密钥；此处兜底校验，缺失则先主动生成，
    # 避免网关因 ENOENT 退出（仅在后端尚未就绪时才会走到）。
    if not GATEWAY_KEY_FILE.exists():
        print("[提示] 网关密钥尚未生成，等待后端初始化…")
        for _ in range(20):
            if GATEWAY_KEY_FILE.exists():
                break
            time.sleep(0.25)
        if not GATEWAY_KEY_FILE.exists():
            print(f"[警告] 网关密钥 {GATEWAY_KEY_FILE} 仍不存在，跳过网关启动（H5 远程桌面不可用）")
            return False
    env = os.environ.copy()
    env.setdefault("RDP_GATEWAY_PORT", str(GATEWAY_PORT))
    rotate_log(GATEWAY_LOG_FILE)
    log_handle = GATEWAY_LOG_FILE.open("ab")
    if sys.platform == "win32":
        kwargs = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        kwargs = {"start_new_session": True}
    proc = subprocess.Popen(
        [node, str(server_js)],
        cwd=str(GATEWAY_DIR),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        **kwargs,
    )
    log_handle.close()
    write_pid(proc.pid, GATEWAY_PID_FILE)
    for _ in range(40):
        if gateway_running():
            actual_pid = find_port_listener_pid(GATEWAY_PORT) or proc.pid
            write_pid(actual_pid, GATEWAY_PID_FILE)
            print(f"[成功] H5 RDP 网关已启动: ws://127.0.0.1:{GATEWAY_PORT}")
            print(f"       PID: {actual_pid}")
            print(f"       日志: {GATEWAY_LOG_FILE}")
            return True
        if not is_process_alive(proc.pid):
            break
        time.sleep(0.2)
    print("[警告] H5 RDP 网关启动超时或失败，请查看日志：")
    print(f"       {GATEWAY_LOG_FILE}")
    if GATEWAY_LOG_FILE.exists():
        print("       --- 日志尾部 ---")
        print("\n".join(GATEWAY_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]))
    return False


def stop_gateway() -> None:
    pid = read_pid(GATEWAY_PID_FILE) or find_port_listener_pid(GATEWAY_PORT)
    if not pid:
        if gateway_running():
            print(f"[警告] H5 RDP 网关端口 {GATEWAY_PORT} 被占用，但无法定位 PID")
        else:
            print("[提示] H5 RDP 网关未运行")
        return
    if not is_process_alive(pid):
        clear_pid(GATEWAY_PID_FILE)
        return
    kill_pid(pid, "H5 RDP 网关")
    clear_pid(GATEWAY_PID_FILE)
    if gateway_running():
        print(f"[警告] H5 RDP 网关进程已终止但端口 {GATEWAY_PORT} 仍被占用，可能有其他实例")
    else:
        print(f"[成功] H5 RDP 网关已停止 (PID: {pid})")


def is_process_alive(pid: int) -> bool:
    try:
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel32.CloseHandle(handle)
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        os.kill(pid, 0)
        return True
    except (OSError, Exception):
        return False


def health_check(timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def status(verbose: bool = True) -> bool:
    pid = read_pid()
    running = health_check()
    gateway_pid = read_pid(GATEWAY_PID_FILE) or find_port_listener_pid(GATEWAY_PORT)
    gateway_ok = gateway_running()
    if verbose:
        if running:
            print(f"[运行] NetOps Studio 正常响应  {HEALTH_URL}  (PID: {pid or '未知'})")
        elif pid and is_process_alive(pid):
            print(f"[异常] 进程 PID {pid} 存在，但服务未响应 {HEALTH_URL}")
        else:
            print("[停止] 服务未运行")
        print(f"       日志文件: {LOG_FILE}")
        if gateway_ok:
            print(f"[运行] H5 RDP 网关正常监听  ws://127.0.0.1:{GATEWAY_PORT}  (PID: {gateway_pid or '未知'})")
        else:
            print("[停止] H5 RDP 网关未运行（H5 远程桌面将报连接失败）")
        print(f"       网关日志: {GATEWAY_LOG_FILE}")
    return running


def start(foreground: bool = False) -> None:
    if health_check():
        print(f"[提示] 服务已在运行: {HEALTH_URL}")
        start_gateway()
        status()
        return

    python = find_python()
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.setdefault("NETOPS_DB_PATH", str(PROJECT_ROOT / "data" / "netops.db"))
    env.setdefault("NETOPS_HOST", HOST)
    env.setdefault("NETOPS_PORT", str(PORT))

    if foreground:
        print(f"[启动] 前台模式，访问 {HEALTH_URL}")
        start_gateway()
        cmd = [str(python), str(PROJECT_ROOT / "backend" / "run.py")]
        try:
            subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=env, check=False)
        except KeyboardInterrupt:
            print("\n[停止] 用户中断")
        return

    # 后台启动：Windows 用 pythonw 隐藏窗口；Linux 用 start_new_session
    rotate_log(LOG_FILE)
    log_handle = LOG_FILE.open("ab")
    if sys.platform == "win32":
        pythonw = python.with_name("pythonw.exe")
        executable = pythonw if pythonw.exists() else python
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        kwargs = {"creationflags": flags}
    else:
        executable = python
        kwargs = {"start_new_session": True}

    cmd = [str(executable), str(PROJECT_ROOT / "backend" / "run.py")]
    proc = subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        **kwargs,
    )
    log_handle.close()
    write_pid(proc.pid)

    for _ in range(40):
        if health_check(timeout=0.5):
            actual_pid = find_listener_pid() or proc.pid
            write_pid(actual_pid)
            print(f"[成功] 服务已启动: http://{HOST}:{PORT}")
            print(f"       PID: {actual_pid}")
            print(f"       日志: {LOG_FILE}")
            print(f"       默认账号: admin / Admin@12345")
            start_gateway()
            return
        if not is_process_alive(proc.pid):
            break
        time.sleep(0.25)

    print("[失败] 服务启动超时或未响应，请查看日志：")
    print(f"       {LOG_FILE}")
    if LOG_FILE.exists():
        print("       --- 日志尾部 ---")
        print("\n".join(LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]))


def stop() -> None:
    pid = read_pid()
    if not pid:
        print("[提示] 未找到 PID 文件，服务可能未通过本脚本启动")
        if health_check():
            print("[警告] 但服务仍在响应，请手动检查端口占用")
    elif not is_process_alive(pid):
        print("[提示] 进程已不存在，清理 PID 文件")
        clear_pid()
    else:
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                os.kill(pid, signal.SIGTERM)
        except OSError as exc:
            print(f"[警告] 终止进程时出错: {exc}")

        for _ in range(20):
            if not is_process_alive(pid):
                break
            time.sleep(0.2)

        clear_pid()
        if health_check():
            print("[警告] 进程已终止但端口仍被占用，可能有其他实例")
        else:
            print("[成功] 服务已停止")
    stop_gateway()


def main() -> None:
    configure_console()
    parser = argparse.ArgumentParser(description="NetOps Studio 服务控制器")
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "foreground"])
    args = parser.parse_args()

    if args.action == "start":
        start()
    elif args.action == "stop":
        stop()
    elif args.action == "restart":
        stop()
        start()
    elif args.action == "status":
        status()
    elif args.action == "foreground":
        start(foreground=True)


if __name__ == "__main__":
    main()

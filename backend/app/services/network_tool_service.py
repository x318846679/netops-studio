"""网络工具服务：主动连通性、端口、DNS、HTTP 等测试与批量任务管理。

设计约束：
- 所有命令均以参数列表交给 ``subprocess.run(shell=False)``，禁止字符串拼 shell；
- 目标主机/端口严格校验，防止把参数当成命令选项注入；
- 批量任务逐目标失败隔离，连接设备/网络等待期间不持有 SQLite 写事务；
- 每个目标单独落结果，任务尾部汇总，历史可追溯。
"""
from __future__ import annotations

import ipaddress
import json
import locale
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import log_action
from app.core.errors import NotFoundError
from app.models.auth import User
from app.models.tools import NetworkToolResult, NetworkToolTask
from app.schemas.tools import ToolRunRequest, ToolTaskOut

SUPPORTED_TOOLS: list[dict[str, Any]] = [
    {
        "code": "ping",
        "label": "Ping 连通性",
        "description": "从服务端向目标发送 ICMP 回显请求，统计丢包与平均时延。",
        "needs_port": False,
        "target_hint": "IP 地址或域名，例如 192.168.1.1",
    },
    {
        "code": "traceroute",
        "label": "路由跟踪",
        "description": "跟踪到目标的路由路径（Windows 使用 tracert，Linux/macOS 使用 traceroute）。",
        "needs_port": False,
        "target_hint": "IP 地址或域名，例如 8.8.8.8",
    },
    {
        "code": "tcp_port",
        "label": "TCP 端口探测",
        "description": "测试目标端口是否可建立 TCP 连接。",
        "needs_port": True,
        "target_hint": "IP 地址或域名，端口在单独字段填写",
    },
    {
        "code": "dns",
        "label": "DNS 解析",
        "description": "解析域名并返回解析到的地址。",
        "needs_port": False,
        "target_hint": "域名，例如 www.example.com",
    },
    {
        "code": "http",
        "label": "HTTP/HTTPS 检查",
        "description": "对 URL 发起 GET/HEAD 请求，记录状态码与响应时延。",
        "needs_port": False,
        "target_hint": "完整 URL，例如 https://example.com/health",
    },
]

_TOOL_LABELS = {item["code"]: item["label"] for item in SUPPORTED_TOOLS}
_HOST_PARTS_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_LATENCY_RE = re.compile(r"(?:time|时间)\s*[=<]\s*([0-9.]+)\s*ms", re.IGNORECASE)


def _now_text() -> str:
    return datetime.now(timezone.utc).isoformat()


def _failure(error: str, summary: str = "测试失败") -> dict[str, Any]:
    return {
        "status": "failed",
        "summary": summary,
        "detail": None,
        "latency_ms": None,
        "error": error[:2000],
    }


def _validate_host(target: str) -> str:
    host = str(target).strip().rstrip(".")
    if not host or len(host) > 253 or host.startswith("-"):
        raise ValueError("目标格式无效")
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    parts = host.split(".")
    if not all(_HOST_PARTS_RE.fullmatch(part) for part in parts):
        raise ValueError("目标只能包含 IP 或合法域名字符")
    return host


def _latency_from_output(output: str) -> float | None:
    values = [float(match.group(1)) for match in _LATENCY_RE.finditer(output)]
    return round(sum(values) / len(values), 2) if values else None


def _windows_system_exe(name: str) -> str:
    """Windows 下优先用 System32 绝对路径，避免服务进程 PATH 解析异常。"""
    if os.name != "nt":
        return name
    candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)
    return candidate if os.path.exists(candidate) else name


def _decode_output(value: bytes | str) -> str:
    if isinstance(value, str):
        return value
    for encoding in ("utf-8", "gbk", locale.getpreferredencoding(False), "cp1252"):
        try:
            return value.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return value.decode("utf-8", errors="replace")


def _subprocess_output(completed: subprocess.CompletedProcess[bytes]) -> str:
    return _decode_output(completed.stdout or b"")[:4000]


def _windows_icmp_ping(target: str, count: int, timeout: int) -> dict[str, Any]:
    """直接调用 Windows IcmpSendEcho，绕开 ping.exe 在长驻服务中的偶发失败。"""
    import ctypes
    from ctypes import wintypes

    class IPOptionInformation(ctypes.Structure):
        _fields_ = [
            ("Ttl", ctypes.c_ubyte),
            ("Tos", ctypes.c_ubyte),
            ("Flags", ctypes.c_ubyte),
            ("OptionsSize", ctypes.c_ubyte),
            ("OptionsData", ctypes.c_void_p),
        ]

    class IcmpEchoReply(ctypes.Structure):
        _fields_ = [
            ("Address", wintypes.ULONG),
            ("Status", wintypes.ULONG),
            ("RoundTripTime", wintypes.ULONG),
            ("DataSize", ctypes.c_ushort),
            ("Reserved", ctypes.c_ushort),
            ("Data", ctypes.c_void_p),
            ("Options", IPOptionInformation),
        ]

    try:
        address = int.from_bytes(socket.inet_aton(socket.gethostbyname(target)), "little")
        iphlpapi = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
        iphlpapi.IcmpCreateFile.restype = wintypes.HANDLE
        iphlpapi.IcmpCreateFile.argtypes = []
        iphlpapi.IcmpCloseHandle.restype = wintypes.BOOL
        iphlpapi.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
        iphlpapi.IcmpSendEcho.restype = wintypes.DWORD
        iphlpapi.IcmpSendEcho.argtypes = [
            wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, ctypes.c_ushort,
            ctypes.POINTER(IPOptionInformation), ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD,
        ]
        handle = iphlpapi.IcmpCreateFile()
        if handle in (None, wintypes.HANDLE(-1).value):
            return _failure("IcmpCreateFile 失败", "ICMP 初始化失败")
        try:
            payload = b"netops-ping"
            request = ctypes.create_string_buffer(payload)
            reply_buffer = ctypes.create_string_buffer(
                ctypes.sizeof(IcmpEchoReply) + len(payload) + 8
            )
            options = IPOptionInformation()
            lines: list[str] = []
            latencies: list[float] = []
            statuses: list[int] = []
            for _ in range(max(1, int(count))):
                received = iphlpapi.IcmpSendEcho(
                    handle,
                    wintypes.ULONG(address),
                    ctypes.cast(request, ctypes.c_void_p),
                    len(payload),
                    ctypes.byref(options),
                    reply_buffer,
                    len(reply_buffer),
                    max(1, int(timeout)) * 1000,
                )
                reply = IcmpEchoReply()
                ctypes.memmove(ctypes.byref(reply), reply_buffer, ctypes.sizeof(reply))
                statuses.append(int(reply.Status))
                if received and reply.Status == 0:
                    latencies.append(float(reply.RoundTripTime))
                    lines.append(f"来自 {target} 的回复: 时间={reply.RoundTripTime}ms")
                else:
                    lines.append(f"来自 {target} 的回复失败: 状态 {reply.Status}")
            if not latencies:
                return _failure(f"ICMP 无响应，状态：{statuses}", "目标不可达")
            latency = round(sum(latencies) / len(latencies), 2)
            return {
                "status": "success",
                "summary": f"Ping 完成，平均时延 {latency} ms",
                "detail": "\n".join(lines[:20]),
                "latency_ms": latency,
                "error": None,
            }
        finally:
            iphlpapi.IcmpCloseHandle(handle)
    except Exception as exc:
        return _failure(f"{type(exc).__name__}: {exc}", "ICMP 探测失败")


def _run_ping(target: str, count: int, timeout: int) -> dict[str, Any]:
    host = _validate_host(target)
    if os.name == "nt":
        command = [_windows_system_exe("ping.exe"), "-4", "-n", str(count), host]
    else:
        command = ["ping", "-c", str(count), "-W", str(max(1, int(timeout))), host]
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "timeout": timeout * 2 + 5,
        "check": False,
    }
    completed = subprocess.run(command, **kwargs)
    output = _subprocess_output(completed)
    if os.name == "nt" and completed.returncode == 5:
        return _windows_icmp_ping(host, count, timeout)
    success = completed.returncode == 0 or "TTL=" in output or "bytes from" in output
    latency = _latency_from_output(output)
    return {
        "status": "success" if success else "failed",
        "summary": f"Ping 完成，平均时延 {latency} ms" if success else "目标不可达",
        "detail": output,
        "latency_ms": latency,
        "error": None if success else (
            (output.strip()[-500:] or f"Ping 未收到响应（退出码 {completed.returncode}）")
        ),
    }


def _run_traceroute(target: str, timeout: int) -> dict[str, Any]:
    host = _validate_host(target)
    if os.name == "nt":
        command = [_windows_system_exe("tracert.exe"), "-d", "-h", "15", host]
    else:
        command = ["traceroute", "-n", "-m", "15", "-w", str(max(1, int(timeout))), host]
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "timeout": timeout * 15 + 5,
        "check": False,
    }
    completed = subprocess.run(command, **kwargs)
    output = _subprocess_output(completed)
    hops = sum(1 for line in output.splitlines() if re.match(r"^\s*\d+\s", line))
    success = completed.returncode == 0
    return {
        "status": "success" if success else "failed",
        "summary": f"路由跟踪完成，共 {hops} 跳" if success else "路由跟踪未完成",
        "detail": output,
        "latency_ms": None,
        "error": None if success else (output.strip()[-500:] or "路由跟踪未返回结果"),
    }


def _run_tcp_port(target: str, port: int, timeout: int) -> dict[str, Any]:
    host = _validate_host(target)
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except Exception as exc:
        return _failure(f"{type(exc).__name__}: {exc}", f"端口 {port} 不可达")
    latency = round((time.perf_counter() - started) * 1000, 2)
    return {
        "status": "success",
        "summary": f"端口 {port} 开放",
        "detail": f"{host}:{port} TCP 连接成功",
        "latency_ms": latency,
        "error": None,
    }


def _run_dns(target: str) -> dict[str, Any]:
    host = _validate_host(target)
    started = time.perf_counter()
    infos = socket.getaddrinfo(host, None)
    addresses = sorted({str(info[4][0]) for info in infos})
    latency = round((time.perf_counter() - started) * 1000, 2)
    return {
        "status": "success",
        "summary": f"解析成功，共 {len(addresses)} 个地址",
        "detail": "\n".join(addresses[:20]),
        "latency_ms": latency,
        "error": None,
    }


def _run_http(target: str, method: str, timeout: int) -> dict[str, Any]:
    request = urllib.request.Request(
        target,
        method=method,
        headers={"User-Agent": "NetOps-Studio/NetworkTool"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            reason = response.reason
            detail = "\n".join(f"{key}: {value}" for key, value in list(response.headers.items())[:20])
    except urllib.error.HTTPError as exc:
        # 收到 HTTP 响应即说明链路可达，4xx/5xx 也应保留为成功结果供判断。
        status = exc.code
        reason = exc.reason
        detail = "\n".join(f"{key}: {value}" for key, value in list(exc.headers.items())[:20])
    latency = round((time.perf_counter() - started) * 1000, 2)
    return {
        "status": "success",
        "summary": f"HTTP {status} {reason}",
        "detail": detail,
        "latency_ms": latency,
        "error": None,
    }


def execute_tool(kind: str, target: str, options: dict[str, Any]) -> dict[str, Any]:
    """执行单个目标的网络测试，任何异常都转成该目标的结果，不影响批量任务。"""
    timeout = int(options.get("timeout", 5))
    try:
        if kind == "ping":
            return _run_ping(target, int(options.get("count", 4)), timeout)
        if kind == "traceroute":
            return _run_traceroute(target, timeout)
        if kind == "tcp_port":
            return _run_tcp_port(target, int(options["port"]), timeout)
        if kind == "dns":
            return _run_dns(target)
        if kind == "http":
            return _run_http(target, str(options.get("http_method", "GET")), timeout)
        return _failure(f"不支持的工具类型：{kind}")
    except FileNotFoundError as exc:
        return _failure(f"系统缺少命令：{exc.filename}")
    except Exception as exc:
        return _failure(f"{type(exc).__name__}: {exc}")


def run_batch(db: Session, payload: ToolRunRequest, user: User | None) -> NetworkToolTask:
    """创建并执行批量测试任务；逐目标失败隔离、逐结果提交。"""
    options: dict[str, Any] = {
        "port": payload.port,
        "timeout": payload.timeout,
        "count": payload.count,
        "http_method": payload.http_method,
    }
    task = NetworkToolTask(
        name=payload.name or f"{_TOOL_LABELS.get(payload.kind, payload.kind)} · {len(payload.targets)} 个目标",
        kind=payload.kind,
        targets=json.dumps(payload.targets, ensure_ascii=False),
        options=json.dumps(options, ensure_ascii=False),
        status="running",
        total=len(payload.targets),
        succeeded=0,
        failed=0,
        created_by=user.id if user else None,
    )
    db.add(task)
    db.flush()
    # 连接/等待网络响应期间不持有写事务。
    db.commit()

    succeeded = 0
    failed = 0
    for target in payload.targets:
        outcome = execute_tool(payload.kind, target, options)
        if outcome["status"] == "success":
            succeeded += 1
        else:
            failed += 1
        db.add(NetworkToolResult(
            task_id=task.id,
            target=target[:500],
            status=outcome["status"],
            summary=(outcome.get("summary") or "")[:255],
            detail=outcome.get("detail"),
            latency_ms=outcome.get("latency_ms"),
            error=outcome.get("error"),
            probed_at=_now_text(),
        ))
        db.flush()
        db.commit()

    task.status = "success" if failed == 0 else ("failed" if succeeded == 0 else "partial")
    task.succeeded = succeeded
    task.failed = failed
    db.flush()
    log_action(
        db,
        "tool.run",
        user_id=user.id if user else None,
        username=user.username if user else "",
        target_type="network_tool_task",
        target_id=task.id,
        after={
            "kind": payload.kind,
            "total": task.total,
            "succeeded": succeeded,
            "failed": failed,
        },
        commit=False,
    )
    db.commit()
    db.refresh(task)
    return task


def task_to_out(task: NetworkToolTask, *, include_results: bool = True) -> ToolTaskOut:
    try:
        targets = json.loads(task.targets or "[]")
    except (TypeError, ValueError):
        targets = []
    try:
        options = json.loads(task.options or "{}")
    except (TypeError, ValueError):
        options = {}
    return ToolTaskOut(
        id=task.id,
        name=task.name,
        kind=task.kind,
        status=task.status,
        total=task.total,
        succeeded=task.succeeded,
        failed=task.failed,
        targets=targets if isinstance(targets, list) else [],
        options=options if isinstance(options, dict) else {},
        created_at=task.created_at,
        updated_at=task.updated_at,
        results=list(task.results) if include_results else [],
    )


def list_tasks(db: Session, *, limit: int = 50, offset: int = 0) -> tuple[int, list[NetworkToolTask]]:
    total = int(db.scalar(select(func.count()).select_from(NetworkToolTask)) or 0)
    rows = list(db.scalars(
        select(NetworkToolTask)
        .order_by(NetworkToolTask.id.desc())
        .offset(offset)
        .limit(limit)
    ))
    return total, rows


def get_task(db: Session, task_id: int) -> NetworkToolTask:
    task = db.get(NetworkToolTask, task_id)
    if task is None:
        raise NotFoundError(f"网络工具任务不存在：{task_id}")
    return task


def delete_task(db: Session, task_id: int) -> None:
    task = get_task(db, task_id)
    db.delete(task)
    db.flush()


def delete_tasks(db: Session, task_ids: list[int]) -> tuple[int, list[int]]:
    """批量删除任务，返回成功数量与未找到的 ID。"""
    unique_ids = list(dict.fromkeys(task_ids))
    rows = list(db.scalars(select(NetworkToolTask).where(NetworkToolTask.id.in_(unique_ids))))
    found = {row.id for row in rows}
    for row in rows:
        db.delete(row)
    db.flush()
    return len(found), [task_id for task_id in unique_ids if task_id not in found]


__all__ = [
    "SUPPORTED_TOOLS",
    "delete_task",
    "delete_tasks",
    "execute_tool",
    "get_task",
    "list_tasks",
    "run_batch",
    "task_to_out",
]

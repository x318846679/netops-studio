"""IPP（Internet Printing Protocol）只读客户端：Get-Jobs 查询设备内部打印队列。

纯标准库实现，不依赖第三方 IPP 库。仅实现查看队列所需的最小子集：

- 构造 IPP 1.1 Get-Jobs 请求（HTTP POST + application/ipp）
- 解析响应中的 job-attributes 组（作业 ID / 名称 / 状态 / 页数 / 用户 / 创建时间）
- 兼容常见打印机 IPP 路径与 631/80 端口回退

所有网络 IO 集中在 _ipp_request，便于测试打桩。
"""
from __future__ import annotations

import socket
import struct
from datetime import datetime, timezone

from app.core.logging import logger

# IPP 常量
_IPP_VERSION = b"\x01\x01"  # IPP 1.1
_OP_GET_JOBS = 0x0002

# 分隔标签
_TAG_END_ATTRIBUTES = 0x03
_TAG_OPERATION_ATTRIBUTES = 0x01
_TAG_JOB_ATTRIBUTES = 0x02

# 值标签
_VAL_INTEGER = 0x21
_VAL_BOOLEAN = 0x22
_VAL_ENUM = 0x23
_VAL_TEXT = 0x41          # textWithoutLanguage
_VAL_NAME = 0x42          # nameWithoutLanguage
_VAL_KEYWORD = 0x44
_VAL_URI = 0x45
_VAL_CHARSET = 0x47
_VAL_NATURAL_LANG = 0x49
_VAL_DATE = 0x31          # dateTime

# job-state（RFC 2911 / RFC 3998）
_JOB_STATE_LABELS = {
    3: "待处理",
    4: "待处理（保留）",
    5: "打印中",
    6: "打印已停止",
    7: "已取消",
    8: "已中止",
    9: "已完成",
}

# 常见 IPP 路径（按命中率排序）
IPP_PATHS = ("/ipp/print", "/ipp", "/print", "/")
IPP_PORTS = (631, 80)


def _attr(tag: int, name: str, value: bytes) -> bytes:
    """编码一个 IPP 属性：value-tag + name-length + name + value-length + value。"""
    name_bytes = name.encode("utf-8")
    return (
        struct.pack(">B", tag)
        + struct.pack(">H", len(name_bytes)) + name_bytes
        + struct.pack(">H", len(value)) + value
    )


def build_get_jobs_request(printer_uri: str, request_id: int = 1) -> bytes:
    """构造 Get-Jobs 请求体；只请求查看队列所需字段，限制返回条数。"""
    body = bytearray(_IPP_VERSION)
    body += struct.pack(">H", _OP_GET_JOBS)
    body += struct.pack(">I", request_id)
    body += struct.pack(">B", _TAG_OPERATION_ATTRIBUTES)
    body += _attr(_VAL_CHARSET, "attributes-charset", b"us-ascii")
    body += _attr(_VAL_NATURAL_LANG, "attributes-natural-language", b"en")
    body += _attr(_VAL_URI, "printer-uri", printer_uri.encode("utf-8"))
    # 只请求未完成作业的关键字段，减少响应体积
    body += _attr(_VAL_KEYWORD, "which-jobs", b"not-completed")
    body += _attr(_VAL_INTEGER, "limit", struct.pack(">I", 100))
    body += struct.pack(">B", _TAG_END_ATTRIBUTES)
    return bytes(body)


def _decode_value(tag: int, raw: bytes) -> object:
    """按值标签把 IPP 原始字节解码为 Python 值。"""
    if tag in (_VAL_INTEGER, _VAL_ENUM):
        if len(raw) >= 4:
            return struct.unpack(">I", raw[:4])[0]
        return None
    if tag == _VAL_BOOLEAN:
        return bool(raw) and raw[0] != 0
    if tag == _VAL_DATE:
        if len(raw) >= 11:
            try:
                year, month, day, hour, minute, second = struct.unpack(
                    ">HBBBBB", raw[:7]
                )
                return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"
            except struct.error:
                return None
        return None
    if tag in (_VAL_TEXT, _VAL_NAME, _VAL_KEYWORD, _VAL_URI, _VAL_CHARSET, _VAL_NATURAL_LANG):
        return raw.decode("utf-8", errors="replace")
    return raw.decode("utf-8", errors="replace") if raw else None


def parse_get_jobs_response(data: bytes) -> dict:
    """解析 IPP 响应体，提取作业列表。

    返回结构：``{"status": int, "jobs": [...]}``；status 为 IPP 状态码，0 表示成功。
    响应中 job-attributes 组(0x02)的每个实例即一个作业；属性名长度为 0 表示
    沿用上一个属性名（IPP 追加值语义）。
    """
    if len(data) < 8:
        raise ValueError("IPP 响应过短")
    status = struct.unpack(">H", data[2:4])[0]
    pos = 8  # 跳过 version(2) + status(2) + request-id(4)
    group = 0
    jobs: list[dict] = []
    current: dict | None = None
    last_name = ""

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag in (0x00, _TAG_OPERATION_ATTRIBUTES, _TAG_JOB_ATTRIBUTES):
            # 遇到新的 job 组时，收尾上一个作业
            if tag == _TAG_JOB_ATTRIBUTES:
                if current is not None:
                    jobs.append(current)
                current = {}
            group = tag
            continue
        if tag == _TAG_END_ATTRIBUTES:
            break
        if tag == 0x04:  # memberAttrName（集合内成员），跳过
            continue
        if pos + 4 > len(data):
            break
        name_len = struct.unpack(">H", data[pos:pos + 2])[0]
        pos += 2
        if name_len:
            name = data[pos:pos + name_len].decode("utf-8", errors="replace")
            pos += name_len
            last_name = name
        else:
            name = last_name
        if pos + 2 > len(data):
            break
        value_len = struct.unpack(">H", data[pos:pos + 2])[0]
        pos += 2
        raw = data[pos:pos + value_len]
        pos += value_len
        if group == _TAG_JOB_ATTRIBUTES and current is not None:
            value = _decode_value(tag, raw)
            if value is not None:
                current[name] = value

    if current is not None:
        jobs.append(current)
    return {"status": status, "jobs": jobs}


def _format_job(raw: dict) -> dict:
    """把解析出的作业属性映射为前端友好结构。"""
    state_code = raw.get("job-state")
    state_code = state_code if isinstance(state_code, int) else None
    return {
        "job_id": raw.get("job-id"),
        "name": raw.get("job-name") or "(未命名作业)",
        "state_code": state_code,
        "state": _JOB_STATE_LABELS.get(state_code, f"未知状态({state_code})" if state_code else "未知"),
        "reasons": raw.get("job-state-reasons") or "",
        "pages": raw.get("job-media-sheets-completed") or raw.get("number-of-documents"),
        "size_kb": raw.get("job-k-octets"),
        "user": raw.get("job-originating-user-name") or "",
        "created_at": raw.get("time-at-creation") or "",
    }


def _ipp_request(ip: str, port: int, path: str, body: bytes, timeout: float) -> bytes:
    """发送 HTTP POST 并返回 IPP 响应体（已剥离 HTTP 头）。"""
    host = f"{ip}:{port}"
    request = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Content-Type: application/ipp\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii") + body
    with socket.create_connection((ip, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(request)
        chunks: list[bytes] = []
        while True:
            piece = sock.recv(65535)
            if not piece:
                break
            chunks.append(piece)
    response = b"".join(chunks)
    header, _, payload = response.partition(b"\r\n\r\n")
    if not payload:
        raise ValueError("IPP 响应无消息体")
    # Chunked 传输解码（部分固件使用）
    if b"transfer-encoding: chunked" in header.lower():
        decoded = bytearray()
        pos = 0
        while pos < len(payload):
            end = payload.find(b"\r\n", pos)
            if end < 0:
                break
            try:
                size = int(payload[pos:end].split(b";")[0], 16)
            except ValueError:
                break
            pos = end + 2
            if size == 0:
                break
            decoded += payload[pos:pos + size]
            pos += size + 2
        payload = bytes(decoded)
    return payload


def get_jobs(ip: str, timeout: float = 3.0, port_hint: int | None = None) -> dict:
    """查询设备内部打印队列。

    依次尝试 IPP 端口与路径，返回：

    ``{"supported": bool, "message": str, "jobs": [...], "endpoint": str | None}``

    网络异常统一视为「不支持 / 不可达」，不抛异常，保持采集容错风格。
    """
    ports = (port_hint, *IPP_PORTS) if port_hint else IPP_PORTS
    seen: set[tuple[int, str]] = set()
    for port in ports:
        for path in IPP_PATHS:
            key = (port, path)
            if key in seen:
                continue
            seen.add(key)
            printer_uri = f"ipp://{ip}:{port}{path}"
            body = build_get_jobs_request(printer_uri)
            try:
                payload = _ipp_request(ip, port, path, body, timeout)
                parsed = parse_get_jobs_response(payload)
            except (OSError, ValueError, struct.error) as exc:
                logger.debug("IPP Get-Jobs 失败 %s:%d%s: %s", ip, port, path, exc)
                continue
            # 0x0000 成功；0x0400 client-error-not-found 等也说明服务存在但无队列
            if parsed["status"] >= 0x0100:
                continue
            jobs = [_format_job(item) for item in parsed["jobs"]]
            if not jobs:
                return {
                    "supported": True,
                    "message": "设备 IPP 服务响应正常，当前没有待处理作业",
                    "jobs": [],
                    "endpoint": f"{ip}:{port}{path}",
                }
            return {
                "supported": True,
                "message": f"共 {len(jobs)} 个待处理作业",
                "jobs": jobs,
                "endpoint": f"{ip}:{port}{path}",
            }
    return {
        "supported": False,
        "message": "设备未响应 IPP Get-Jobs（631/80 端口均不可用或未开启 IPP 服务）",
        "jobs": [],
        "endpoint": None,
    }


__all__ = [
    "build_get_jobs_request", "parse_get_jobs_response", "get_jobs",
    "_attr", "_decode_value", "_format_job", "IPP_PATHS", "IPP_PORTS",
]

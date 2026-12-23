"""IPP（Internet Printing Protocol）只读客户端：Get-Printer-Attributes + Get-Jobs 查询设备队列。

纯标准库实现，不依赖第三方 IPP 库。报文格式与 pyipp 对齐，关键点：

- 先发 Get-Printer-Attributes（请求 printer-state / queued-job-count /
  printer-state-reasons / printer-is-accepting-jobs），刻意不请求部分固件
  不支持的 printer-state-message；
- 再发 Get-Jobs，带明确的 requested-attributes 列表，**不发 limit**——
  许多打印机固件不支持 limit，会返回 client-error-bad-request 导致整次查询失败；
- 解析 printer-attributes 组与 job-attributes 组（作业 ID / 名称 / 状态 /
  页数 / 用户 / 创建时间），兼容 name-length=0 的多值/追加语义；
- 兼容常见打印机 IPP 路径与 631/80 端口回退。

所有网络 IO 集中在 _ipp_request，便于测试打桩。
"""
from __future__ import annotations

import socket
import struct

from app.core.logging import logger

# IPP 常量：与 pyipp 默认报文对齐（部分固件要求 IPP 2.0 + utf-8 + requesting-user-name）
_IPP_VERSION = b"\x02\x00"  # IPP 2.0
_IPP_VERSION_11 = b"\x01\x01"  # IPP 1.1（回退）
_CHARSET = b"utf-8"
_NATURAL_LANG = b"en-US"
_REQUESTING_USER_NAME = b"PythonIPP"
_OP_GET_JOBS = 0x000A          # RFC 8011 Get-Jobs（0x0002 是 Print-Job）
_OP_GET_PRINTER_ATTRIBUTES = 0x000B

# 分隔标签
_TAG_END_ATTRIBUTES = 0x03
_TAG_OPERATION_ATTRIBUTES = 0x01
_TAG_JOB_ATTRIBUTES = 0x02
_TAG_PRINTER_ATTRIBUTES = 0x04

# 请求的属性列表（与 pyipp 参考实现一致，避免部分固件不支持的属性）
_PRINTER_REQUESTED_ATTRS = (
    "printer-name",
    "printer-state",
    "printer-state-reasons",
    "queued-job-count",
    "printer-is-accepting-jobs",
)
_JOB_REQUESTED_ATTRS = (
    "job-id",
    "job-name",
    "job-state",
    "job-state-reasons",
    "job-originating-user-name",
    "job-impressions-completed",
    "job-media-sheets-completed",
    "job-k-octets",
    "time-at-creation",
)

# 值标签
_VAL_INTEGER = 0x21
_VAL_BOOLEAN = 0x22
_VAL_ENUM = 0x23
_VAL_TEXT = 0x41          # textWithoutLanguage
_VAL_NAME = 0x42          # nameWithoutLanguage
_VAL_KEYWORD = 0x44
_VAL_URI = 0x45
_VAL_CHARSET = 0x47        # charset
_VAL_NATURAL_LANG = 0x48   # naturalLanguage（RFC 8011；0x49 非法会导致 bad-request）
_VAL_DATE = 0x31          # dateTime

# printer-state（RFC 2911）
_PRINTER_STATE_LABELS = {
    3: "空闲",
    4: "打印中",
    5: "停止/异常",
}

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


def _attr_multi(tag: int, name: str, values: tuple[str, ...]) -> bytes:
    """编码一个多值 IPP 属性：首值带 name，后续值 name-length=0（追加语义）。"""
    out = bytearray()
    for idx, val in enumerate(values):
        raw = val.encode("utf-8")
        name_bytes = name.encode("utf-8") if idx == 0 else b""
        out += struct.pack(">B", tag)
        out += struct.pack(">H", len(name_bytes)) + name_bytes
        out += struct.pack(">H", len(raw)) + raw
    return bytes(out)


def _operation_header(op: int, printer_uri: str, request_id: int,
                      version: bytes = _IPP_VERSION) -> bytearray:
    """构造 IPP 操作头；属性顺序与 pyipp 一致（部分固件对顺序/字段敏感）。"""
    body = bytearray(version)
    body += struct.pack(">H", op)
    body += struct.pack(">I", request_id)
    body += struct.pack(">B", _TAG_OPERATION_ATTRIBUTES)
    body += _attr(_VAL_CHARSET, "attributes-charset", _CHARSET)
    body += _attr(_VAL_NATURAL_LANG, "attributes-natural-language", _NATURAL_LANG)
    body += _attr(_VAL_URI, "printer-uri", printer_uri.encode("utf-8"))
    body += _attr(_VAL_NAME, "requesting-user-name", _REQUESTING_USER_NAME)
    return body


def build_get_printer_attributes_request(printer_uri: str, request_id: int = 1,
                                         version: bytes = _IPP_VERSION) -> bytes:
    """构造 Get-Printer-Attributes 请求：获取打印机状态、排队数、告警。"""
    body = _operation_header(_OP_GET_PRINTER_ATTRIBUTES, printer_uri, request_id, version)
    body += _attr_multi(_VAL_KEYWORD, "requested-attributes", _PRINTER_REQUESTED_ATTRS)
    body += struct.pack(">B", _TAG_END_ATTRIBUTES)
    return bytes(body)


def build_get_jobs_request(printer_uri: str, request_id: int = 1,
                           minimal: bool = False,
                           version: bytes = _IPP_VERSION) -> bytes:
    """构造 Get-Jobs 请求体；只请求未完成作业与查看队列所需字段。

    注意：**不带 limit**——许多固件不支持 limit 会返回 client-error-bad-request。
    ``minimal=True`` 时连 requested-attributes 也不带，作为对老旧固件的最简回退。
    """
    body = _operation_header(_OP_GET_JOBS, printer_uri, request_id, version)
    body += _attr(_VAL_KEYWORD, "which-jobs", b"not-completed")
    if not minimal:
        body += _attr_multi(_VAL_KEYWORD, "requested-attributes", _JOB_REQUESTED_ATTRS)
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


def _put_attr(target: dict, name: str, value: object) -> None:
    """写入属性；同名追加时累积为列表（IPP 多值语义）。"""
    if name in target:
        prev = target[name]
        if isinstance(prev, list):
            prev.append(value)
        else:
            target[name] = [prev, value]
    else:
        target[name] = value


def _parse_attributes(data: bytes) -> dict:
    """通用 IPP 响应解析：按组收集 operation / printer / jobs 属性。

    返回 ``{"status": int, "operation": dict, "printer": dict, "jobs": [dict]}``。
    属性名长度为 0 表示沿用上一个属性名（IPP 追加值语义），同名多值累积为列表。
    """
    if len(data) < 8:
        raise ValueError("IPP 响应过短")
    status = struct.unpack(">H", data[2:4])[0]
    pos = 8  # 跳过 version(2) + status(2) + request-id(4)
    group = 0
    operation: dict = {}
    printer: dict = {}
    jobs: list[dict] = []
    current: dict | None = None
    target: dict | None = None
    last_name = ""

    def select_target() -> dict | None:
        if group == _TAG_OPERATION_ATTRIBUTES:
            return operation
        if group == _TAG_PRINTER_ATTRIBUTES:
            return printer
        if group == _TAG_JOB_ATTRIBUTES:
            nonlocal current
            if current is None:
                current = {}
                jobs.append(current)
            return current
        return None

    while pos < len(data):
        tag = data[pos]
        pos += 1
        # 组标签：0x01 operation / 0x02 job / 0x04 printer / 0x00 reserved
        if tag in (0x00, _TAG_OPERATION_ATTRIBUTES, _TAG_JOB_ATTRIBUTES, _TAG_PRINTER_ATTRIBUTES):
            group = tag
            current = None
            target = None
            continue
        if tag == _TAG_END_ATTRIBUTES:
            break
        if tag == 0x2A:  # memberAttrName（集合内成员），跳过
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
        if target is None:
            target = select_target()
        if target is not None:
            value = _decode_value(tag, raw)
            if value is not None:
                _put_attr(target, name, value)

    return {"status": status, "operation": operation, "printer": printer, "jobs": jobs}


def parse_get_jobs_response(data: bytes) -> dict:
    """解析 Get-Jobs 响应体，提取作业列表。

    返回结构：``{"status": int, "jobs": [...], "printer": dict}``；status 为 IPP
    状态码，0 表示成功。
    """
    parsed = _parse_attributes(data)
    return {"status": parsed["status"], "jobs": parsed["jobs"], "printer": parsed["printer"]}


def parse_printer_attributes_response(data: bytes) -> dict:
    """解析 Get-Printer-Attributes 响应体，提取打印机状态信息。"""
    parsed = _parse_attributes(data)
    return {"status": parsed["status"], "printer": parsed["printer"]}


def _reasons_text(value: object) -> str:
    """把 printer/job-state-reasons（标量或列表）归一化为逗号分隔文本。"""
    if value is None:
        return ""
    if isinstance(value, list):
        parts = [str(v) for v in value if v and str(v).lower() != "none"]
        return ", ".join(parts)
    text = str(value)
    return "" if text.lower() == "none" else text


def _format_job(raw: dict) -> dict:
    """把解析出的作业属性映射为前端友好结构。"""
    state_code = raw.get("job-state")
    state_code = state_code if isinstance(state_code, int) else None
    pages = (
        raw.get("job-impressions-completed")
        if raw.get("job-impressions-completed") is not None
        else raw.get("job-media-sheets-completed")
    )
    if pages is None:
        pages = raw.get("number-of-documents")
    return {
        "job_id": raw.get("job-id"),
        "name": raw.get("job-name") or "(未命名作业)",
        "state_code": state_code,
        "state": _JOB_STATE_LABELS.get(state_code, f"未知状态({state_code})" if state_code else "未知"),
        "reasons": _reasons_text(raw.get("job-state-reasons")),
        "pages": pages,
        "size_kb": raw.get("job-k-octets"),
        "user": raw.get("job-originating-user-name") or "",
        "created_at": raw.get("time-at-creation") or "",
    }


def _format_printer(raw: dict) -> dict:
    """把 Get-Printer-Attributes 属性映射为前端友好结构。"""
    state = raw.get("printer-state")
    state = state if isinstance(state, int) else None
    queued = raw.get("queued-job-count")
    queued = queued if isinstance(queued, int) else None
    return {
        "printer_name": raw.get("printer-name") or "",
        "printer_state": state,
        "printer_state_text": _PRINTER_STATE_LABELS.get(state, f"未知状态({state})" if state else "未知"),
        "queued_count": queued,
        "accepting_jobs": raw.get("printer-is-accepting-jobs"),
        "warnings": _reasons_text(raw.get("printer-state-reasons")),
    }


def _ipp_request(ip: str, port: int, path: str, body: bytes, timeout: float) -> bytes:
    """发送 HTTP POST 并返回 IPP 响应体（已剥离 HTTP 头）。"""
    host = f"{ip}:{port}"
    request = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        "Content-Type: application/ipp\r\n"
        "Accept: application/ipp, text/plain, */*\r\n"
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
            # 1) 先探测打印机属性（状态/排队数/告警）；失败仅忽略，不阻断 Get-Jobs
            printer_info: dict = {}
            try:
                pa_body = build_get_printer_attributes_request(printer_uri)
                pa_payload = _ipp_request(ip, port, path, pa_body, timeout)
                pa_parsed = parse_printer_attributes_response(pa_payload)
                if pa_parsed["status"] < 0x0100 and pa_parsed["printer"]:
                    printer_info = _format_printer(pa_parsed["printer"])
            except (OSError, ValueError, struct.error) as exc:
                logger.debug("IPP Get-Printer-Attributes 失败 %s:%d%s: %s", ip, port, path, exc)

            # 2) Get-Jobs：带 requested-attributes、不带 limit；失败时回退最简请求
            parsed: dict | None = None
            for minimal in (False, True):
                body = build_get_jobs_request(printer_uri, minimal=minimal)
                try:
                    payload = _ipp_request(ip, port, path, body, timeout)
                    candidate = parse_get_jobs_response(payload)
                except (OSError, ValueError, struct.error) as exc:
                    logger.debug("IPP Get-Jobs 失败 %s:%d%s(minimal=%s): %s",
                                 ip, port, path, minimal, exc)
                    break
                if candidate["status"] < 0x0100:
                    parsed = candidate
                    break
                logger.debug("IPP Get-Jobs 状态码 %s %s:%d%s(minimal=%s)",
                             hex(candidate["status"]), ip, port, path, minimal)
                # 带 requested-attributes 被拒时（如 client-error-bad-request），回退最简请求
            if parsed is None:
                continue

            # Get-Jobs 响应里也可能带 printer-attributes 组，用于补充打印机状态
            if not printer_info and parsed.get("printer"):
                printer_info = _format_printer(parsed["printer"])
            jobs = [_format_job(item) for item in parsed["jobs"]]
            result = {
                "supported": True,
                "message": f"共 {len(jobs)} 个待处理作业" if jobs else "设备 IPP 服务响应正常，当前没有待处理作业",
                "jobs": jobs,
                "endpoint": f"{ip}:{port}{path}",
                "printer": printer_info,
            }
            return result
    return {
        "supported": False,
        "message": "设备未响应 IPP Get-Jobs（631/80 端口均不可用或未开启 IPP 服务）",
        "jobs": [],
        "endpoint": None,
        "printer": {},
    }


__all__ = [
    "build_get_jobs_request", "build_get_printer_attributes_request",
    "parse_get_jobs_response", "parse_printer_attributes_response", "get_jobs",
    "_attr", "_attr_multi", "_decode_value", "_format_job", "_format_printer",
    "IPP_PATHS", "IPP_PORTS",
]

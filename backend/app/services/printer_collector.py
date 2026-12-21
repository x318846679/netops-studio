"""打印机采集器：SNMP 标准 MIB + TCP 端口探测，跨品牌适配。

不依赖厂商私有 SDK；型号差异通过 Printer.oid_overrides 覆盖 OID 即可。
所有外部 IO 集中在 snmp_get / probe_port / _socket_send，便于测试打桩。
"""
from __future__ import annotations

import re
import socket
from datetime import datetime

from app.core.errors import ConflictError
from app.core.logging import logger

OID_SYS_DESCR = "1.3.6.1.2.1.1.1.0"
OID_SYS_NAME = "1.3.6.1.2.1.1.5.0"
OID_PRINTER_STATUS = "1.3.6.1.2.1.25.3.5.1.1.1"
OID_ERROR_STATE = "1.3.6.1.2.1.25.3.5.1.2.1"
OID_TONER_LEVEL = "1.3.6.1.2.1.43.11.1.1.9.1.1"
OID_TONER_CAPACITY = "1.3.6.1.2.1.43.11.1.1.8.1.1"
OID_DRUM_LEVEL = "1.3.6.1.2.1.43.11.1.1.9.1.2"
OID_DRUM_CAPACITY = "1.3.6.1.2.1.43.11.1.1.8.1.2"
# 不同固件对总印量 OID 实现不一致，按顺序探测第一个有值的
PAGE_COUNTER_OIDS = (
    "1.3.6.1.2.1.43.10.2.1.4.1.1",
    "1.3.6.1.2.1.43.5.1.1.11.1",
    "1.3.6.1.2.1.43.11.1.1.7.1.1",
)

# hrPrinterDetectedErrorState 位定义（低字节 + 高字节）
_ERROR_BITS = [
    (0x80, 0, "纸将尽"), (0x40, 0, "缺纸"), (0x20, 0, "碳粉/墨水不足"),
    (0x10, 0, "碳粉/墨水耗尽"), (0x08, 0, "前盖未关"), (0x04, 0, "卡纸"),
    (0x02, 0, "设备离线"), (0x01, 0, "需要维护"),
    (0x80, 1, "纸盒缺失"), (0x40, 1, "出纸盒缺失"), (0x20, 1, "耗材缺失"),
    (0x10, 1, "出纸盒将满"), (0x08, 1, "出纸盒已满"), (0x04, 1, "纸盒为空"),
    (0x02, 1, "定期维护逾期"),
]

_PJL_TEST_PAGE = (
    b"\x1b%-12345X@PJL JOB NAME=\"NetOps Test\"\r\n"
    b"@PJL SET COPIES=1\r\n"
    b"@PJL ENTER LANGUAGE=POSTSCRIPT\r\n"
    b"%!PS-Adobe-3.0\r\n"
    b"/Helvetica findfont 20 scalefont setfont\r\n"
    b"72 720 moveto (NetOps Studio - Test Print OK) show\r\n"
    b"72 680 moveto (If you can read this, the printer is healthy.) show\r\n"
    b"showpage\r\n"
    b"\x1b%-12345X@PJL EOJ\r\n\x1b%-12345X"
)

_PJL_CLEAR = (
    b"\x1b%-12345X@PJL JOB\r\n"
    b"@PJL UJOB ALL\r\n"
    b"@PJL RESET\r\n"
    b"\x1b%-12345X"
)


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _oid(printer, key: str, default: str) -> str:
    overrides = getattr(printer, "oid_overrides", None) or {}
    return str(overrides.get(key) or default)


def _ber_length(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    encoded = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _ber_length(len(value)) + value


def _encode_integer(value: int) -> bytes:
    if value == 0:
        raw = b"\x00"
    else:
        raw = value.to_bytes((value.bit_length() + 8) // 8, "big", signed=True)
    return _tlv(0x02, raw)


def _encode_oid(oid: str) -> bytes:
    arcs = [int(part) for part in oid.strip().split(".") if part]
    if len(arcs) < 2:
        raise ValueError(f"非法 OID：{oid}")
    result = bytearray([40 * arcs[0] + arcs[1]])
    for arc in arcs[2:]:
        if arc < 0:
            raise ValueError(f"非法 OID：{oid}")
        chunk = [arc & 0x7F]
        arc >>= 7
        while arc:
            chunk.append((arc & 0x7F) | 0x80)
            arc >>= 7
        result.extend(reversed(chunk))
    return _tlv(0x06, bytes(result))


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    if offset + 2 > len(data):
        raise ValueError("SNMP 响应截断")
    tag = data[offset]
    first = data[offset + 1]
    if first < 0x80:
        length = first
        start = offset + 2
    else:
        count = first & 0x7F
        if not count or offset + 2 + count > len(data):
            raise ValueError("SNMP 长度字段非法")
        length = int.from_bytes(data[offset + 2:offset + 2 + count], "big")
        start = offset + 2 + count
    end = start + length
    if end > len(data):
        raise ValueError("SNMP 响应截断")
    return tag, data[start:end], end


def _decode_oid(value: bytes) -> str:
    if not value:
        return ""
    first = value[0]
    arcs = [first // 40, first % 40]
    current = 0
    for byte in value[1:]:
        current = (current << 7) | (byte & 0x7F)
        if not byte & 0x80:
            arcs.append(current)
            current = 0
    return ".".join(str(arc) for arc in arcs)


def _snmp_response_value(data: bytes, oid: str) -> str | None:
    """解析 GetResponse PDU，返回目标 OID 的值字符串。"""
    tag, body, _ = _read_tlv(data, 0)
    if tag != 0x30:
        return None
    _tag, _value, _ = _read_tlv(body, 0)
    offset = 0
    for _ in range(2):  # version + community
        _tag, _value, offset = _read_tlv(body, offset)
    pdu_tag, pdu_body, _ = _read_tlv(body, offset)
    if pdu_tag not in (0xA0, 0xA2):  # GetRequest / GetResponse
        return None
    offset = 0
    for _ in range(3):  # request-id + error-status + error-index
        _tag, _value, offset = _read_tlv(pdu_body, offset)
    list_tag, varbinds, _ = _read_tlv(pdu_body, offset)
    if list_tag != 0x30:
        return None
    offset = 0
    while offset < len(varbinds):
        seq_tag, seq, offset = _read_tlv(varbinds, offset)
        if seq_tag != 0x30:
            continue
        oid_tag, oid_value, pos = _read_tlv(seq, 0)
        if oid_tag != 0x06:
            continue
        value_tag, value, _ = _read_tlv(seq, pos)
        if _decode_oid(oid_value) != oid:
            continue
        if value_tag in (0x02, 0x41, 0x42, 0x43, 0x46):  # INTEGER/Counter/Gauge/TimeTicks
            return str(int.from_bytes(value, "big", signed=value_tag == 0x02))
        if value_tag == 0x04:  # OCTET STRING
            return value.decode("utf-8", errors="replace")
        if value_tag == 0x05:  # NULL
            return None
        return value.hex()
    return None


def snmp_get(ip: str, oid: str, community: str = "public", timeout: float = 2.0) -> str | None:
    """读取单个 OID（SNMP v2c GET）；失败返回 None，不抛异常（采集容错）。"""
    try:
        request_id = 1
        varbind = _tlv(0x30, _encode_oid(oid) + _tlv(0x05, b""))
        pdu = _tlv(0xA0, _encode_integer(request_id) + _encode_integer(0)
                   + _encode_integer(0) + _tlv(0x30, varbind))
        message = _tlv(0x30, _encode_integer(1) + _tlv(0x04, community.encode()) + pdu)

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(message, (ip, 161))
            data, _ = sock.recvfrom(65535)
        return _snmp_response_value(data, oid)
    except Exception as exc:  # 网络/编码异常统一视为采集失败
        logger.debug("SNMP 读取失败 %s %s: %s", ip, oid, exc)
        return None


def snmp_get_int(ip: str, oid: str, community: str, timeout: float) -> int | None:
    raw = snmp_get(ip, oid, community, timeout)
    if raw is None:
        return None
    try:
        return int(float(raw.strip()))
    except ValueError:
        return None


def probe_port(ip: str, port: int, timeout: float = 1.5) -> bool:
    """探测 TCP 端口是否开放（9100 打印端口 / 80 管理后台）。"""
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _socket_send(ip: str, port: int, payload: bytes, timeout: float = 3.0) -> None:
    """向底层打印端口发送 PJL/PS 数据。"""
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout) as sock:
            sock.sendall(payload)
    except OSError as exc:
        raise ConflictError(f"无法连接打印端口 {ip}:{port}：{exc}") from exc


def decode_error_state(raw: str | None) -> list[str]:
    """解析 hrPrinterDetectedErrorState 位图，返回中文故障原因。"""
    if not raw:
        return []
    text = raw.strip().lower().replace("0x", "")
    if not all(ch in "0123456789abcdef" for ch in text):
        return []
    try:
        value = int(text, 16)
    except ValueError:
        return []
    if value == 0:
        return []
    length = max(2, len(text) // 2 * 2)
    data = value.to_bytes(length // 2, "big")
    result: list[str] = []
    for mask, index, label in _ERROR_BITS:
        if index < len(data) and data[index] & mask:
            result.append(label)
    return result or ["未知故障"]


def _percent(level: int | None, capacity: int | None) -> int | None:
    if level is None or capacity is None or capacity <= 0:
        return None
    return max(0, min(100, round(level * 100 / capacity)))


def collect(printer) -> dict:
    """采集单台打印机状态，返回结果字典（不写库）。"""
    ip = printer.ip
    community = printer.snmp_community or "public"
    timeout = float(printer.snmp_timeout or 2.0)

    status_raw = snmp_get_int(
        ip, _oid(printer, "printer_status", OID_PRINTER_STATUS), community, timeout
    )
    error_raw = snmp_get(ip, _oid(printer, "error_state", OID_ERROR_STATE), community, timeout)
    errors = decode_error_state(error_raw)

    toner = _percent(
        snmp_get_int(ip, _oid(printer, "toner_level", OID_TONER_LEVEL), community, timeout),
        snmp_get_int(ip, _oid(printer, "toner_capacity", OID_TONER_CAPACITY), community, timeout),
    )
    drum = _percent(
        snmp_get_int(ip, _oid(printer, "drum_level", OID_DRUM_LEVEL), community, timeout),
        snmp_get_int(ip, _oid(printer, "drum_capacity", OID_DRUM_CAPACITY), community, timeout),
    )

    page_oid = _oid(printer, "total_pages", "")
    candidates = [page_oid] if page_oid else list(PAGE_COUNTER_OIDS)
    pages: int | None = None
    for oid in candidates:
        pages = snmp_get_int(ip, oid, community, timeout)
        if pages is not None:
            break

    sys_descr = snmp_get(ip, OID_SYS_DESCR, community, timeout)
    port_open = probe_port(ip, printer.print_port or 9100, min(timeout, 1.5))
    snmp_ok = status_raw is not None or error_raw is not None or sys_descr is not None or pages is not None

    if errors:
        status = "error"
    elif status_raw in (4, 5):  # printing / warmup
        status = "printing"
    elif snmp_ok:
        status = "online"
    elif not port_open:
        status = "offline"
    else:
        # SNMP 不通但打印端口开放：可能是 Community 不对或固件限制
        status = "unknown"

    return {
        "status": status,
        "toner_percent": toner,
        "drum_percent": drum,
        "total_pages": pages,
        "error_codes": errors,
        "last_error": "、".join(errors) if errors else None,
        "last_seen_at": now_text() if (snmp_ok or port_open) else None,
        "snmp_ok": snmp_ok,
        "print_port_open": port_open,
        "sys_descr": sys_descr,
    }


OID_INPUT_STATUS = "1.3.6.1.2.1.43.8.2.1.5.1"
OID_OUTPUT_STATUS = "1.3.6.1.2.1.43.9.2.1.5.1"
OID_ALERT_CODE = "1.3.6.1.2.1.43.16.5.1.2.1"
OID_SERIAL = "1.3.6.1.2.1.43.5.1.1.13.1"

_TRAY_STATUS = {
    1: "其他", 2: "未知", 3: "就绪", 4: "未就绪", 5: "不可用",
}
_ALERT_CODE_LABELS = {
    2: "其他告警", 3: "未知告警", 4: "缺纸", 5: "碳粉不足", 6: "碳粉耗尽",
    7: "卡纸", 8: "前盖未关", 9: "出纸盒已满", 10: "输出托盘满",
    11: "定影器异常", 12: "耗材缺失", 13: "纸盒缺失",
}

# AI 兼容分析使用的标准 MIB 证据点；键名与 Printer.oid_overrides 保持一致。
COMPATIBILITY_OIDS = (
    ("sys_descr", OID_SYS_DESCR, "设备描述"),
    ("sys_name", OID_SYS_NAME, "设备名称"),
    ("printer_status", OID_PRINTER_STATUS, "打印机状态"),
    ("error_state", OID_ERROR_STATE, "错误状态"),
    ("toner_level", OID_TONER_LEVEL, "碳粉余量"),
    ("toner_capacity", OID_TONER_CAPACITY, "碳粉容量"),
    ("drum_level", OID_DRUM_LEVEL, "硒鼓余量"),
    ("drum_capacity", OID_DRUM_CAPACITY, "硒鼓容量"),
    ("total_pages", PAGE_COUNTER_OIDS[0], "总印量"),
    ("input_status", OID_INPUT_STATUS, "纸盒状态"),
    ("output_status", OID_OUTPUT_STATUS, "出纸盘状态"),
    ("alert_table", OID_ALERT_CODE, "活动告警"),
    ("serial", OID_SERIAL, "序列号"),
)


def normalize_oid(value: str) -> str:
    """校验并规范化点分十进制 OID。"""
    oid = str(value or "").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)+", oid):
        raise ValueError("OID 必须是点分十进制格式，如 1.3.6.1.2.1.1.1.0")
    arcs = [int(part) for part in oid.split(".")]
    if arcs[0] > 2:
        raise ValueError("OID 首段必须在 0~2 之间")
    return oid


def probe_oid(ip: str, oid: str, community: str = "public",
              timeout: float = 2.0) -> dict:
    """读取任意单个 OID，用于验证 AI 建议或人工候选值。"""
    normalized = normalize_oid(oid)
    value = snmp_get(ip, normalized, community, timeout)
    return {
        "oid": normalized,
        "value": value[:300] if value is not None else None,
        "ok": value is not None,
        "probed_at": now_text(),
    }


def probe_compatibility(printer) -> dict:
    """逐项探测标准 MIB，形成品牌兼容性的原始证据表。"""
    ip = printer.ip
    community = printer.snmp_community or "public"
    timeout = float(printer.snmp_timeout or 2.0)
    overrides = getattr(printer, "oid_overrides", None) or {}
    probes = []
    for key, default_oid, label in COMPATIBILITY_OIDS:
        oid = _oid(printer, key, default_oid)
        value = snmp_get(ip, oid, community, timeout)
        probes.append({
            "key": key,
            "label": label,
            "oid": oid,
            "value": value[:300] if value is not None else None,
            "ok": value is not None,
            "overridden": bool(overrides.get(key)),
        })
    return {"generated_at": now_text(), "probes": probes}


def ping_host(ip: str, timeout: float = 1.5) -> tuple[bool, int | None]:
    """ICMP 探测；返回 (是否可达, RTT 毫秒)。"""
    import platform
    import re
    import subprocess

    count_flag = "-n" if platform.system().lower() == "windows" else "-c"
    timeout_flag = "-w" if platform.system().lower() == "windows" else "-W"
    timeout_ms = int(timeout * 1000) if platform.system().lower() == "windows" else int(timeout)
    try:
        result = subprocess.run(
            ["ping", count_flag, "1", timeout_flag, str(timeout_ms), ip],
            capture_output=True, text=True, timeout=timeout + 1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        text = result.stdout or ""
        match = re.search(r"(?:time|时间)\s*[=<]\s*(\d+(?:\.\d+)?)\s*ms", text, re.I)
        rtt = int(float(match.group(1))) if match else None
        reachable = result.returncode == 0
        return reachable, rtt
    except (OSError, subprocess.SubprocessError):
        return False, None


def snmp_status_text(value: int | None, mapping: dict[int, str]) -> str | None:
    if value is None:
        return None
    return mapping.get(value, f"代码 {value}")


def diagnose(printer) -> dict:
    """一键诊断：网络 → 端口 → SNMP 深采 → 配置核对，输出可执行的诊断报告。"""
    ip = printer.ip
    community = printer.snmp_community or "public"
    timeout = float(printer.snmp_timeout or 2.0)
    reachable, rtt = ping_host(ip, min(timeout, 1.5))
    ports = {
        str(port): probe_port(ip, port, min(timeout, 1.5))
        for port in (printer.print_port or 9100, 515, 631)
    }
    base = collect(printer)

    input_status = snmp_status_text(
        snmp_get_int(ip, _oid(printer, "input_status", OID_INPUT_STATUS), community, timeout),
        _TRAY_STATUS,
    )
    output_status = snmp_status_text(
        snmp_get_int(ip, _oid(printer, "output_status", OID_OUTPUT_STATUS), community, timeout),
        _TRAY_STATUS,
    )
    alert_codes = []
    for index in range(1, 6):
        oid = _oid(printer, "alert_table", OID_ALERT_CODE.rsplit(".", 1)[0]) + f".{index}"
        code = snmp_get_int(ip, oid, community, timeout)
        if code is not None:
            alert_codes.append(_ALERT_CODE_LABELS.get(code, f"告警代码 {code}"))
    serial = snmp_get(
        ip, _oid(printer, "serial", OID_SERIAL), community, timeout
    )

    sections = [
        {
            "key": "network", "title": "网络连通性",
            "items": [
                {"label": "Ping", "value": f"通 · {rtt} ms" if reachable and rtt is not None else ("通" if reachable else "不通"),
                 "ok": reachable},
                {"label": "设备 IP", "value": ip, "ok": None},
            ],
        },
        {
            "key": "ports", "title": "服务端口",
            "items": [
                {"label": f"TCP {port}", "value": "开放" if opened else "关闭", "ok": opened}
                for port, opened in ports.items()
            ],
        },
        {
            "key": "snmp", "title": "SNMP 设备状态",
            "items": [
                {"label": "SNMP 响应", "value": "正常" if base["snmp_ok"] else "无响应", "ok": base["snmp_ok"]},
                {"label": "设备状态", "value": base["status"], "ok": base["status"] not in ("error", "offline")},
                {"label": "检测到的错误", "value": "、".join(base["error_codes"]) or "无", "ok": not base["error_codes"]},
                {"label": "碳粉/墨水", "value": f"{base['toner_percent']}%" if base["toner_percent"] is not None else "未获取",
                 "ok": None if base["toner_percent"] is None else base["toner_percent"] > 10},
                {"label": "纸盒状态", "value": input_status or "未获取", "ok": None if input_status is None else input_status == "就绪"},
                {"label": "出纸盘状态", "value": output_status or "未获取", "ok": None if output_status is None else output_status == "就绪"},
                {"label": "活动告警", "value": "、".join(alert_codes) or "无", "ok": not alert_codes},
                {"label": "总印量", "value": str(base["total_pages"]) if base["total_pages"] is not None else "未获取", "ok": None},
                {"label": "设备型号", "value": base.get("sys_descr") or printer.model or "未获取", "ok": None},
                {"label": "序列号", "value": serial or "未配置厂商 OID", "ok": None},
            ],
        },
        {
            "key": "config", "title": "平台配置",
            "items": [
                {"label": "SNMP Community", "value": community, "ok": None},
                {"label": "打印端口", "value": str(printer.print_port), "ok": None},
                {"label": "绑定驱动", "value": getattr(printer, "driver_name", None) or "未绑定", "ok": None},
                {"label": "位置", "value": printer.location or "未登记", "ok": None},
            ],
        },
        {
            "key": "terminal", "title": "Windows 打印服务（终端侧）",
            "items": [
                {"label": "Spooler 服务", "value": "需终端诊断脚本采集", "ok": None},
                {"label": "本地打印队列", "value": "需终端诊断脚本采集", "ok": None},
                {"label": "驱动安装状态", "value": "需终端诊断脚本采集", "ok": None},
            ],
        },
    ]

    findings = []
    if not reachable and not any(ports.values()) and not base["snmp_ok"]:
        findings.append({
            "severity": "error", "title": "设备完全不可达",
            "cause": "网络链路中断或设备断电",
            "evidence": "Ping 不通、所有端口关闭、SNMP 无响应",
            "suggestion": "先检查网线/电源与交换机端口；确认 IP 未被改动后再执行远程复位。",
        })
    elif reachable and not ports.get(str(printer.print_port or 9100)):
        findings.append({
            "severity": "error", "title": "打印端口未开放",
            "cause": "打印服务异常或防火墙拦截",
            "evidence": f"Ping 通但 TCP {printer.print_port or 9100} 关闭",
            "suggestion": "检查设备网络服务与防火墙；可先远程复位再重试。",
        })
    if base["error_codes"]:
        findings.append({
            "severity": "error", "title": "设备上报硬件故障",
            "cause": "、".join(base["error_codes"]),
            "evidence": f"hrPrinterDetectedErrorState: {base['last_error']}",
            "suggestion": "按故障原因处理：卡纸/缺纸需现场处理；作业卡死可先清队列复位并测试打印。",
        })
    if base["toner_percent"] is not None and base["toner_percent"] <= 10:
        findings.append({
            "severity": "warning", "title": "耗材即将耗尽",
            "cause": f"碳粉/墨水剩余 {base['toner_percent']}%",
            "evidence": "prtMarkerSuppliesLevel / MaxCapacity",
            "suggestion": "在耗材台账登记更换，并核对绑定耗材型号。",
        })
    if input_status and input_status not in ("就绪", "其他", "未知"):
        findings.append({
            "severity": "warning", "title": "纸盒状态异常",
            "cause": input_status,
            "evidence": "prtInputStatus",
            "suggestion": "检查纸盒是否缺纸或未正确插入。",
        })
    if alert_codes:
        findings.append({
            "severity": "warning", "title": "Printer-MIB 活动告警",
            "cause": "、".join(alert_codes),
            "evidence": "prtAlertTable",
            "suggestion": "结合上面状态核对具体告警项。",
        })
    if not findings:
        findings.append({
            "severity": "info", "title": "未发现设备侧异常",
            "cause": "网络、端口、SNMP 状态均正常",
            "evidence": "诊断各项检查通过",
            "suggestion": "若仍无法打印，请在员工电脑运行终端诊断脚本检查 Spooler 与本地队列。",
        })

    return {
        "generated_at": now_text(),
        "sections": sections,
        "findings": findings,
        "summary": "；".join(f["title"] for f in findings),
    }


def send_test_page(printer) -> None:
    _socket_send(printer.ip, printer.print_port or 9100, _PJL_TEST_PAGE)


def _pjl_password_line(password: str | None) -> bytes:
    """生成 PJL 作业密码指令；拒绝换行/控制字符，防止注入额外 PJL 命令。"""
    if not password:
        return b""
    clean = password.strip()
    if not clean:
        return b""
    if len(clean) > 128 or any(ch in clean for ch in "\r\n\x1b") or any(ord(ch) < 32 for ch in clean):
        raise ValueError("PJL 作业密码含非法字符或超长，已拒绝发送")
    escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
    return f'@PJL JOB PASSWORD="{escaped}"\r\n'.encode("ascii", errors="ignore")


def clear_jobs(printer, pjl_password: str | None = None) -> str:
    """远程清空打印队列/复位：发送 PJL UJOB ALL + RESET。

    带 PJL 作业密码的机型会在作业头插入 ``@PJL JOB PASSWORD``，
    否则受密码保护的作业不会被取消。
    """
    payload = _PJL_CLEAR
    password_line = _pjl_password_line(pjl_password)
    if password_line:
        payload = (
            b"\x1b%-12345X@PJL JOB\r\n" + password_line
            + b"@PJL UJOB ALL\r\n@PJL RESET\r\n\x1b%-12345X"
        )
    _socket_send(printer.ip, printer.print_port or 9100, payload)
    return "已向打印端口发送 PJL 作业取消与复位指令（含作业密码）" if password_line else "已向打印端口发送 PJL 作业取消与复位指令"

__all__ = [
    "collect", "diagnose", "decode_error_state", "normalize_oid", "ping_host",
    "probe_oid", "probe_port", "probe_compatibility", "snmp_get", "snmp_get_int",
    "snmp_status_text", "send_test_page", "clear_jobs", "_pjl_password_line", "now_text",
    "COMPATIBILITY_OIDS", "OID_SYS_DESCR", "OID_SYS_NAME", "OID_INPUT_STATUS",
    "OID_OUTPUT_STATUS", "OID_ALERT_CODE", "OID_SERIAL",
]

"""打印机跨品牌兼容诊断：AI 建议 + 规则降级。

AI 只输出建议，不写库、不修改 OID 覆盖；候选 OID 必须经人工验证后应用。
"""
from __future__ import annotations

from typing import Any

from app.services import ai_service, printer_collector

ALLOWED_OID_KEYS = {
    "printer_status", "error_state", "toner_level", "toner_capacity",
    "drum_level", "drum_capacity", "total_pages", "input_status",
    "output_status", "alert_table", "serial",
}

SYSTEM_PROMPT = """你是企业打印机的 SNMP 兼容性诊断助手。目标：根据已采集的诊断报告和逐项 OID 探测结果，判断品牌/固件差异导致的 MIB 不兼容，并给出可验证的 OID 覆盖建议。

只输出一个 JSON 对象，不要输出 Markdown 代码块，字段如下：
{
  "brand_guess": "识别到的品牌或未知",
  "compatibility_score": 0-100 的数字,
  "summary": "不超过 120 字的兼容性判断",
  "findings": [{"title": "简短标题", "detail": "依据与解释", "severity": "error|warning|info"}],
  "oid_suggestions": [{"key": "允许列表内的键名", "oid": "点分十进制 OID", "reason": "为什么建议验证它", "confidence": "high|medium|low"}],
  "next_steps": ["可执行下一步"]
}

约束：
- 只能依据给定上下文，不得编造探测结果或设备返回值。
- oid_suggestions.key 只能是：printer_status, error_state, toner_level, toner_capacity, drum_level, drum_capacity, total_pages, input_status, output_status, alert_table, serial。
- oid 必须是点分十进制数字；不确定时 confidence=low，并在 reason 中说明应查厂商 MIB。
- 不要输出 SNMP Community、管理密码、凭据或任何敏感信息。
- 不要声称已经修改平台配置；建议必须经过人工验证和应用。
"""

_BRAND_KEYWORDS = (
    ("hewlett", "HP"), ("hp ", "HP"), ("brother", "Brother"),
    ("kyocera", "京瓷"), ("canon", "Canon"), ("epson", "Epson"),
    ("lexmark", "Lexmark"), ("xerox", "Xerox"), ("ricoh", "理光"),
    ("samsung", "Samsung"), ("sharp", "夏普"), ("toshiba", "东芝"),
    ("konica", "柯美"), ("deli", "得力"),
)


def _text(value: Any, default: str = "", limit: int = 300) -> str:
    if value is None:
        return default
    text = str(value).strip()
    return (text[:limit] or default)


def _value_for_key(probe: dict, key: str) -> str | None:
    for row in probe.get("probes", []):
        if row.get("key") == key:
            return row.get("value")
    return None


def _brand_guess(probe: dict, report: dict) -> str:
    description = _value_for_key(probe, "sys_descr") or ""
    if not description:
        for section in report.get("sections", []):
            for item in section.get("items", []):
                if item.get("label") == "设备型号":
                    description = str(item.get("value") or "")
                    break
    lowered = description.lower()
    for keyword, brand in _BRAND_KEYWORDS:
        if keyword in lowered:
            return brand
    return "未知（需人工确认）"


def _rule_fallback(report: dict, probe: dict) -> dict:
    rows = probe.get("probes", [])
    missing = [row for row in rows if not row.get("ok")]
    missing_keys = {row.get("key") for row in missing}
    brand = _brand_guess(probe, report)
    findings: list[dict] = []
    suggestions: list[dict] = []

    if "printer_status" in missing_keys:
        suggestions.append({
            "key": "printer_status", "oid": printer_collector.OID_PRINTER_STATUS,
            "reason": "标准 Host Resources MIB 状态点无响应，部分固件改在 PrintMIB 或厂商私有节点上报。",
            "confidence": "medium", "verified": False, "value": None,
        })
    if "error_state" in missing_keys:
        suggestions.append({
            "key": "error_state", "oid": printer_collector.OID_ERROR_STATE,
            "reason": "hrPrinterDetectedErrorState 未返回，可能导致故障原因无法自动识别。",
            "confidence": "medium", "verified": False, "value": None,
        })
    if missing_keys & {"toner_level", "toner_capacity"}:
        suggestions.append({
            "key": "toner_level", "oid": printer_collector.OID_TONER_LEVEL,
            "reason": "标准耗材 MIB 未返回，需确认设备是否使用私有耗材 OID 或未启用 SNMP 耗材上报。",
            "confidence": "medium", "verified": False, "value": None,
        })
    if "total_pages" in missing_keys:
        suggestions.append({
            "key": "total_pages", "oid": printer_collector.PAGE_COUNTER_OIDS[1],
            "reason": "常用页计数器 OID 均未返回，可验证另一标准计数节点或厂商私有节点。",
            "confidence": "low", "verified": False, "value": None,
        })

    if missing:
        findings.append({
            "title": f"{len(missing)} 个标准 OID 未响应",
            "detail": "、".join(str(row.get("label") or row.get("key")) for row in missing[:8]),
            "severity": "warning",
        })
    if brand.startswith("未知"):
        findings.append({
            "title": "品牌识别失败",
            "detail": "sysDescr 与设备型号均无可识别关键字，建议核对设备固件与厂商 MIB。",
            "severity": "info",
        })
    if not findings:
        findings.append({
            "title": "标准 MIB 均可读取",
            "detail": "未发现明显的 OID 兼容性缺口，若仍无法采集请核对 Community 与固件 SNMP 配置。",
            "severity": "info",
        })

    score = max(20, 100 - 12 * len(missing))
    return {
        "brand_guess": brand,
        "compatibility_score": score,
        "summary": f"识别为 {brand}，{len(missing)} 个标准 OID 未响应；建议先验证下方候选 OID。",
        "findings": findings,
        "oid_suggestions": suggestions,
        "next_steps": [
            "点击候选 OID 的「验证」确认设备是否返回值。",
            "验证成功后点击「应用覆盖」，仅覆盖对应字段，原值仍可在打印机配置中恢复。",
            "若候选 OID 均无响应，请查阅该品牌/固件 MIB 或开启设备 SNMP 完整 MIB 支持。",
        ],
    }


def _normalize_result(data: dict, fallback: dict) -> dict:
    result = dict(fallback)
    result["brand_guess"] = _text(data.get("brand_guess"), fallback["brand_guess"], 80)
    result["summary"] = _text(data.get("summary"), fallback["summary"], 200)

    try:
        score = int(float(data.get("compatibility_score")))
        result["compatibility_score"] = max(0, min(100, score))
    except (TypeError, ValueError):
        pass

    findings = []
    for item in data.get("findings", [])[:8]:
        if not isinstance(item, dict):
            continue
        title = _text(item.get("title"), limit=80)
        if not title:
            continue
        severity = _text(item.get("severity"), "info", 16)
        findings.append({
            "title": title,
            "detail": _text(item.get("detail"), limit=400),
            "severity": severity if severity in ("error", "warning", "info") else "info",
        })
    if findings:
        result["findings"] = findings

    suggestions = []
    for item in data.get("oid_suggestions", [])[:8]:
        if not isinstance(item, dict):
            continue
        key = _text(item.get("key"), limit=64)
        if key not in ALLOWED_OID_KEYS:
            continue
        try:
            oid = printer_collector.normalize_oid(item.get("oid"))
        except ValueError:
            continue
        confidence = _text(item.get("confidence"), "low", 16)
        suggestions.append({
            "key": key, "oid": oid,
            "reason": _text(item.get("reason"), "AI 建议验证该 OID", 400),
            "confidence": confidence if confidence in ("high", "medium", "low") else "low",
            "verified": False, "value": None,
        })
    if suggestions:
        result["oid_suggestions"] = suggestions

    steps = [
        _text(item, limit=300) for item in data.get("next_steps", [])[:8]
        if _text(item, limit=300)
    ]
    if steps:
        result["next_steps"] = steps
    return result


def analyze(report: dict, probe: dict) -> dict:
    """生成兼容诊断；AI 不可用时自动降级为本地规则建议。"""
    fallback = _rule_fallback(report, probe)
    context = {
        "printer": {
            "id": report.get("printer_id"),
            "name": report.get("printer_name"),
            "brand": next((
                item.get("value") for section in report.get("sections", [])
                for item in section.get("items", []) if item.get("label") == "设备型号"
            ), None),
            "oid_overrides": report.get("oid_overrides", {}),
        },
        "diagnosis": {
            "summary": report.get("summary"),
            "findings": report.get("findings", [])[:10],
            "sections": [
                {
                    "title": section.get("title"),
                    "items": [
                        {"label": item.get("label"), "value": item.get("value"), "ok": item.get("ok")}
                        for item in section.get("items", [])[:20]
                    ],
                }
                for section in report.get("sections", [])
            ],
        },
        "oid_probe": probe,
    }
    data, source = ai_service.structured_assist(
        "printer_compatibility", SYSTEM_PROMPT, context, fallback
    )
    result = _normalize_result(data if isinstance(data, dict) else {}, fallback)
    result.update({
        "source": source,
        "generated_at": printer_collector.now_text(),
        "probe": probe,
    })
    return result

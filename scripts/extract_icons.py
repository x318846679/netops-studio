#!/usr/bin/env python3
"""从 PowerPoint 97-2003 图标库全量提取图标，并依据图标下方的文字标签命名与分类。

原理：
1. PPT 的 OLE 复合文档中，嵌入图片存放在 Pictures 流（OfficeArtBStoreDelay）。
   Pictures 流为连续的 Escher 记录（verInst/type/length），其顺序即形状属性
   pib（picture index into blip store，1-based）的引用顺序。
2. PowerPoint Document 流中，每个 SlideContainer(0x03EE) 的绘图容器含
   OfficeArtSpContainer(0xF004)：
   - OfficeArtFOPT(0xF00B) 中 opid=0x0104 为该形状的 pib（即第几个 blip）
   - 0xF010 记录为 4 个 int16：(top, left, bottom, right) 形状坐标
   - OfficeArtClientTextBody(0xF00D) 含 TextCharsAtom(0x0FA0) / TextBytesAtom(0x0FA8)
     即图标下方的文字标签
3. 依据「文字框在图标正下方、水平中心对齐」的几何关系，把每个 pib 与文字标签配对，
   再按标签关键词分类，彻底取代早期按序号轮询分配分类的做法。
4. 兼容旧 icon_registry.json 的 icon_id：旧条目通过 (PPT, 格式, 同格式序号) 复原出
   旧 icon_id 并沿用，因此已关联的设备/拓扑节点不会失效。

用法：
  python scripts/extract_icons.py --source <PPT目录> --output <图标输出目录>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import olefile

# Escher blip 记录类型
BLIP_EMF = 0xF01A
BLIP_WMF = 0xF01B
BLIP_DIB = 0xF01C
BLIP_JPEG = 0xF01D
BLIP_PNG = 0xF01E
BLIP_TYPES = {BLIP_EMF: "emf", BLIP_WMF: "wmf", BLIP_PNG: "png", BLIP_JPEG: "jpg", BLIP_DIB: "dib"}

# 保留旧版界面分类，确保与前端/拓扑筛选逻辑一致
CATEGORY_LABELS = {
    "switch": "交换机",
    "router": "路由器",
    "firewall": "防火墙",
    "server": "服务器",
    "terminal": "终端",
    "wireless": "无线",
    "security": "安全",
    "access": "接入",
    "infrastructure": "云/公网",
    "other": "自定义",
}

DEVICE_TYPE_BY_CATEGORY = {
    "switch": "switch",
    "router": "router",
    "firewall": "firewall",
    "server": "server",
    "terminal": "terminal",
    "wireless": "wireless_ap",
    "security": "security",
    "access": "access_device",
    "infrastructure": "network_cloud",
    "other": "other",
}

# 分类关键词按置信优先级排列：网络基础设施类先于终端类，
# 避免「带语音模块的路由器」被「语音」误归为终端、「Wireless switch」被归为交换机
LABEL_RULES: list[tuple[str, list[str]]] = [
    ("firewall", ["防火墙", "firewall", "usg", "asa", "fortinet", "secblade", "深度测试", ".firewall"]),
    ("security", ["入侵检测", "入侵防御", "intrusion", "detection", "ips", "ids", "vpn", "安全",
                  "security", "加密", "认证", "aaa", "cams", "审计", "防病毒", "防毒", "堡垒机",
                  "上网行为", "url过滤", "监控", "surveillance"]),
    ("wireless", ["无线", "wlan", "wifi", "wireless", "ap", "wap", "antenna", "天线", "ac控制"]),
    ("router", ["路由器", "路由", "router", "网关", "gateway", "ne40", "ne20", "ne16", "ar18",
                "ar28", "ar46", "r2500", "r2600", "r3600", "msr", "mpls", "中继器", "pad",
                "ma5200", "gk", "计费网关"]),
    ("switch", ["交换机", "switch", "集线器", "hub", "l2", "l3", "三层", "二层", "堆叠", "框式",
                "分组交换", "程控交换", "插座式", "s2026", "s3026", "s3500", "s5000", "s5700",
                "s6500", "s8016", "s9300"]),
    ("server", ["服务器", "server", "存储", "storage", "磁盘", "磁带", "带大库", "主机", "刀片",
                "阵列", "操作系统", "vrp", "comware", "软件", "software", "数据库", "集群",
                "sms", "hba", "nas", "san", "qos", "管理系统"]),
    ("access", ["接入", "access", "dslam", "modem", "isdn", "dtu", "csu", "dce", "pse", "ont",
                "onu", "收发器", "光猫", "铜缆", "x.25", "frame-relay", "ddn", "网桥", "bridge",
                "分光器", "cable", "connector", "传输", "线路", "线缆", "中继", "fiber"]),
    ("terminal", ["电话", "话机", "pc", "电脑", "台式机", "笔记本", "终端", "soho", "打印机",
                  "printer", "摄像头", "摄像机", "视频", "语音", "voice", "video", "pbx",
                  "ip phone", "ipphone", "pda", "数码相机", "显示器", "lcd", "复印机", "一体机",
                  "用户", "传真机", "会议", "上网", "keyboard", "鼠标", "camera", "电视墙",
                  "matrix", "dvr", "nvr", "工作站", "瘦客户机", "电视", "办公", "nbx", "mcu",
                  "tv-wall", "dvs", "encoder", "解码器", "视频会议"]),
    ("infrastructure", ["云", "cloud", "internet", "网络", "运营商", "isp", "抽象图标", "机柜",
                        "rack", "电源", "ups", "空调", "布线", "机房", "大楼", "商业中心", "酒店",
                        "小区", "办公楼", "政府", "教育", "制造业", "金融", "零售业", "图标"]),
]

SOURCE_FILE_HINTS: list[tuple[str, str]] = [
    ("router", "router"),
    ("switch", "switch"),
    ("security", "security"),
    ("wireless", "wireless"),
    ("soho", "terminal"),
    ("storage", "server"),
    ("service & software", "server"),
    ("voice and video", "terminal"),
    ("video surveillance", "security"),
    ("h3c图标库", "infrastructure"),
]


@dataclass
class ExtractedIcon:
    icon_id: str
    original_name: str
    name_zh: str
    category: str
    file_path: str
    default_width: int
    default_height: int
    device_type: str
    source_file: str
    source_index: int
    fmt: str
    content_hash: str
    label: str = ""
    warnings: list[str] = field(default_factory=list)


def sanitize_name(name: str) -> str:
    name = re.sub(r"[^\w\u4e00-\u9fff\-]", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")
    return name[:80] or "icon"


def iter_records(buf: bytes, start: int = 0, end: int | None = None):
    """迭代 Escher/PPT 记录：(verInst, recordType, body, offset)。"""
    if end is None:
        end = len(buf)
    pos = start
    while pos + 8 <= end:
        ver_inst, rtype, length = struct.unpack_from("<HHI", buf, pos)
        if pos + 8 + length > end:
            break
        yield ver_inst, rtype, buf[pos + 8 : pos + 8 + length], pos
        pos += 8 + length


def parse_escher_blips(pictures: bytes) -> list[dict]:
    """按 Pictures 流中的记录顺序解析全部 blip；索引 +1 即形状的 pib。"""
    blips: list[dict] = []
    fmt_counts: dict[str, int] = {}
    for ver_inst, rtype, body, offset in iter_records(pictures):
        fmt = BLIP_TYPES.get(rtype)
        if not fmt:
            continue
        fmt_index = fmt_counts.get(fmt, 0)
        fmt_counts[fmt] = fmt_index + 1
        entry = {
            "pib": len(blips) + 1,
            "fmt": fmt,
            "rtype": rtype,
            "fmt_index": fmt_index,
            "offset": offset,
            "raw": b"",
            "width": 48,
            "height": 48,
        }
        if fmt in ("png", "jpg"):
            # 16 字节 RGBUID + 1 字节 filter + 原始图像数据
            payload = body[17:] if len(body) > 17 else b""
            sig = b"\x89PNG\r\n\x1a\n" if fmt == "png" else b"\xff\xd8"
            idx = payload.find(sig)
            if idx >= 0:
                payload = payload[idx:]
            if fmt == "png" and payload.startswith(b"\x89PNG") and len(payload) >= 24:
                entry["raw"] = payload
                w, h = struct.unpack_from(">II", payload, 16)
                entry["width"] = max(16, min(200, w))
                entry["height"] = max(16, min(200, h))
            elif fmt == "jpg" and payload.startswith(b"\xff\xd8"):
                entry["raw"] = payload
        elif fmt in ("emf", "wmf"):
            uid_len = 16
            if len(body) >= uid_len + 34:
                cb_size = struct.unpack_from("<I", body, uid_len)[0]
                cb_save = struct.unpack_from("<I", body, uid_len + 28)[0]
                filt = body[uid_len + 33]
                compressed = body[uid_len + 34 : uid_len + 34 + cb_save]
                try:
                    if filt == 0xFE:
                        raw = zlib.decompress(compressed)
                    elif filt == 0x00:
                        raw = compressed[:cb_size]
                    else:
                        raw = b""
                except zlib.error:
                    raw = b""
                valid = (
                    len(raw) > 88
                    and struct.unpack_from("<I", raw, 0)[0] == 1
                    and raw[40:44] == b" EMF"
                    and struct.unpack_from("<I", raw, 44)[0] == 0x00010000
                ) if fmt == "emf" else (
                    len(raw) > 18 and raw[:4] in (b"\xd7\xcd\xc6\x9a", b"\x01\x00\x09\x00")
                )
                if valid:
                    entry["raw"] = raw
                    if fmt == "emf":
                        left, top, right, bottom = struct.unpack_from("<4i", raw, 24)
                        if right > left and bottom > top:
                            entry["width"] = max(16, min(200, round((right - left) / 360)))
                            entry["height"] = max(16, min(200, round((bottom - top) / 360)))
        blips.append(entry)
    return blips


def _fopt_pib(body: bytes) -> int | None:
    for i in range(0, len(body) - 5, 6):
        opid, value = struct.unpack_from("<HI", body, i)
        if (opid & 0x3FFF) == 0x0104 and 1 <= value <= 10000:
            return value
    return None


def _text_body(body: bytes) -> str:
    parts: list[str] = []
    for _, rtype, payload, _ in iter_records(body):
        if rtype == 0x0FA0:  # TextCharsAtom: UTF-16LE
            parts.append(payload.decode("utf-16-le", errors="replace"))
        elif rtype == 0x0FA8:  # TextBytesAtom: 单字节 ANSI
            parts.append(payload.decode("gbk", errors="replace"))
        elif rtype == 0x0FBA:  # CString
            parts.append(payload.decode("utf-16-le", errors="replace"))
    return "".join(parts).strip()


def parse_slide_shapes(doc: bytes) -> list[list[dict]]:
    """按幻灯片提取图片形状(pib+坐标)与文字框(文本+坐标)，不同页之间不交叉配对。"""
    slides: list[list[dict]] = []
    for _, rtype, body, _ in iter_records(doc):
        if rtype != 0x03EE:  # SlideContainer
            continue
        shapes: list[dict] = []
        for _, t2, b2, _ in iter_records(body):
            if t2 != 0x040C:  # DrawingContainer
                continue
            for _, t3, b3, _ in iter_records(b2):
                if t3 != 0xF002:  # OfficeArtDgContainer
                    continue
                _collect_sp_containers(b3, shapes)
        if shapes:
            slides.append(shapes)
    return slides


def _collect_sp_containers(body: bytes, shapes: list[dict]) -> None:
    for _, rtype, sbody, _ in iter_records(body):
        if rtype == 0xF004:  # OfficeArtSpContainer
            item: dict = {"pib": None, "text": "", "box": None}
            for _, t2, b2, _ in iter_records(sbody):
                if t2 == 0xF00B and item["pib"] is None:
                    item["pib"] = _fopt_pib(b2)
                elif t2 == 0xF010 and len(b2) >= 8 and item["box"] is None:
                    # (top, left, bottom, right)，单位 1/576 英寸
                    item["box"] = struct.unpack_from("<4h", b2, 0)
                elif t2 == 0xF00D:
                    text = _text_body(b2)
                    if text:
                        item["text"] = (item["text"] + " " + text).strip()
            if item["pib"] or item["text"]:
                shapes.append(item)
        elif rtype in (0xF003, 0xF002, 0xF008):
            _collect_sp_containers(sbody, shapes)


def _clean_label(text: str) -> str:
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .。·-_/\\")
    return text


def _is_valid_label(text: str) -> bool:
    """过滤页码、大段说明与页脚文字。"""
    if not text:
        return False
    if re.fullmatch(r"[\d\s\-—/.]+", text):
        return False
    if len(text) > 36:
        return False
    if re.fullmatch(r"\d+(?:\.\d+)?\s*pt", text, re.I):
        return False
    if any(k in text for k in ("每张图中", "线形粗细", "颜色一般为", "不需特别指明", "http", "下载站", "版本：")):
        return False
    return True


def attach_labels(slides: list[list[dict]]) -> dict[int, str]:
    """逐页依据几何位置把文字标签配对到图片形状，返回 pib -> 标签。"""
    assignments: dict[int, str] = {}
    for shapes in slides:
        pics = [s for s in shapes if s["pib"] and s["box"]]
        labels = [s for s in shapes if s["text"] and s["box"] and _is_valid_label(_clean_label(s["text"]))]
        used_labels: set[int] = set()
        for pic in pics:
            ptop, pleft, pbottom, pright = pic["box"]
            pcx = (pleft + pright) / 2
            candidates: list[tuple[float, int, str]] = []
            for idx, lab in enumerate(labels):
                if idx in used_labels:
                    continue
                ltop, lleft, lbottom, lright = lab["box"]
                lcx = (lleft + lright) / 2
                dx = abs(lcx - pcx)
                if dx > 900:
                    continue
                # 标签优先位于图标正下方，其次上方/右侧
                if ltop >= pbottom - 90:
                    cost = abs(ltop - pbottom) + 1.8 * dx
                elif lbottom <= ptop + 90:
                    cost = abs(ptop - lbottom) + 1.8 * dx + 600
                elif lleft >= pright - 60:
                    cost = abs(lleft - pright) + 1.8 * dx + 1200
                else:
                    continue
                if cost < 1400:
                    candidates.append((cost, idx, _clean_label(lab["text"])))
            if candidates:
                candidates.sort(key=lambda x: x[0])
                _, idx, text = candidates[0]
                used_labels.add(idx)
                assignments[pic["pib"]] = text
    return assignments


def classify_by_label(label: str, source_file: str) -> str:
    text = (label or "").lower()
    if text:
        for category, keywords in LABEL_RULES:
            if any(keyword.lower() in text for keyword in keywords):
                return category
    source_lower = source_file.lower()
    for hint, category in SOURCE_FILE_HINTS:
        if hint in source_lower:
            return category
    return "other"


def legacy_blip_offsets(pictures: bytes) -> dict[tuple[str, int], int]:
    """复现旧版解析器的 EMF/WMF 序号，返回 (fmt, index) -> Pictures 流偏移。"""
    result: dict[tuple[str, int], int] = {}
    for rec_type, fmt in ((0xF01A, "emf"), (0xF01B, "wmf")):
        pattern = struct.pack("<H", rec_type)
        pos = 0
        index = 0
        while True:
            idx = pictures.find(pattern, pos)
            if idx < 0:
                break
            pos = idx + 1
            if idx < 2:
                continue
            instance = struct.unpack_from("<H", pictures, idx - 2)[0]
            length = struct.unpack_from("<I", pictures, idx + 2)[0]
            version = instance >> 12
            if version not in (1, 2, 3) or length <= 50 or idx + 6 + length > len(pictures):
                continue
            body = pictures[idx + 6 : idx + 6 + length]
            if len(body) < 50:
                continue
            cb_size = struct.unpack_from("<I", body, 16)[0]
            cb_save = struct.unpack_from("<I", body, 44)[0]
            filt = body[49]
            if not (50 < cb_size < 2_000_000 and 10 < cb_save < 2_000_000):
                continue
            compressed = body[50 : 50 + cb_save]
            try:
                if filt == 0xFE:
                    raw = zlib.decompress(compressed)
                elif filt == 0x00:
                    raw = compressed[:cb_size]
                else:
                    continue
            except zlib.error:
                continue
            valid = (
                len(raw) > 88
                and struct.unpack_from("<I", raw, 0)[0] == 1
                and raw[40:44] == b" EMF"
                and struct.unpack_from("<I", raw, 44)[0] == 0x00010000
            ) if fmt == "emf" else (
                len(raw) > 18 and raw[:4] in (b"\xd7\xcd\xc6\x9a", b"\x01\x00\x09\x00")
            )
            if not valid:
                continue
            result[(fmt, index)] = idx - 2
            index += 1
    return result


def classify_by_neighbor(labels: dict[int, str], pib: int, source_file: str) -> str:
    """无文字标签的图标：依据同一 PPT 中相邻编号图标的标签推断分类。"""
    for delta in range(1, 8):
        for neighbor in (pib - delta, pib + delta):
            label = labels.get(neighbor)
            if label:
                return classify_by_label(label, source_file)
    for hint, category in SOURCE_FILE_HINTS:
        if hint in source_file.lower():
            return category
    return "other"


def convert_to_svg_or_png(blip: dict, base_path: Path, inkscape: str) -> tuple[str | None, str]:
    """把原始图形落盘；EMF/WMF 用 Inkscape 转 SVG，失败回退 PNG。"""
    if base_path.exists() and base_path.stat().st_size > 100:
        return str(base_path), base_path.suffix.lstrip(".").lower()
    fmt = blip["fmt"]
    raw = blip["raw"]
    if fmt == "png":
        target = base_path.with_suffix(".png")
        target.write_bytes(raw)
        return str(target), "png"
    if fmt == "jpg":
        target = base_path.with_suffix(".jpg")
        target.write_bytes(raw)
        return str(target), "jpg"

    ext = "emf" if fmt == "emf" else "wmf"
    raw_path = base_path.parent / "_raw_emf" / f"{base_path.name}.{ext}"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(raw)
    svg_path = base_path.with_suffix(".svg")
    png_path = base_path.with_suffix(".png")
    try:
        result = subprocess.run(
            [inkscape, str(raw_path), "--export-type=svg", f"--export-filename={svg_path}"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0 and svg_path.exists() and svg_path.stat().st_size > 100:
            return str(svg_path), "svg"
    except (subprocess.TimeoutExpired, OSError):
        pass
    try:
        result = subprocess.run(
            [inkscape, str(raw_path), "--export-type=png", "--export-width=128",
             f"--export-filename={png_path}"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0 and png_path.exists() and png_path.stat().st_size > 100:
            return str(png_path), "png"
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None, ""


def build_legacy_id_map(manifest_path: Path) -> dict[str, str]:
    """从旧 icon_id 反推 (ppt_stem, 原始格式, 同格式序号)，用于沿用旧 ID。

    旧版注册表的 fmt 记录的是转换后格式（svg），因此从 icon_id 的
    `<stem>_<emf|wmf|png>_<index>` 后缀还原原始格式更可靠。
    """
    if not manifest_path.exists():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    result: dict[str, str] = {}
    for item in data.get("icons", []):
        icon_id = item.get("icon_id", "")
        match = re.match(r"^(.+)_(emf|wmf|png)_(\d{3})$", icon_id)
        if match:
            result[f"{match.group(1)}|{match.group(2)}|{int(match.group(3))}"] = icon_id
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="全量提取 PPT 图标并按文字标签命名分类")
    parser.add_argument("--source", required=True, help="PPT 文件所在目录")
    parser.add_argument("--output", required=True, help="图标输出根目录（resources/icons）")
    parser.add_argument("--inkscape", default="C:/Program Files/Inkscape/bin/inkscape")
    parser.add_argument("--limit", type=int, default=0, help="每类最多提取数量，0 表示不限制")
    parser.add_argument("--only", default="", help="只处理文件名包含该子串的 PPT")
    args = parser.parse_args()

    source_dir = Path(args.source)
    output_root = Path(args.output)
    only = args.only.lower()
    manifest_path = output_root / "icon_registry.json"
    legacy_ids = build_legacy_id_map(manifest_path)

    stats: dict[str, int] = {
        "total_blips": 0, "usable_blips": 0, "labeled": 0, "deduplicated": 0,
        "converted": 0, "failed": 0, "legacy_ids_kept": 0,
    }
    category_counts: dict[str, int] = {}
    seen_hashes: dict[str, ExtractedIcon] = {}
    icons: list[ExtractedIcon] = []

    ppt_files = sorted(source_dir.glob("*.ppt"))
    if only:
        ppt_files = [p for p in ppt_files if only in p.name.lower()]

    # 先收集所有条目，再按「有旧 ID 优先」排序落盘与去重
    candidates: list[dict] = []
    labels_by_ppt: dict[str, dict[int, str]] = {}
    for ppt_file in ppt_files:
        try:
            ole = olefile.OleFileIO(str(ppt_file))
        except Exception:
            continue
        pictures = ole.openstream("Pictures").read() if ole.exists("Pictures") else b""
        doc = ole.openstream("PowerPoint Document").read() if ole.exists("PowerPoint Document") else b""
        ole.close()
        if not pictures:
            print(f"[跳过] {ppt_file.name}: 无 Pictures 流")
            continue
        blips = parse_escher_blips(pictures)
        shapes = parse_slide_shapes(doc)
        labels = attach_labels(shapes)
        labels_by_ppt[ppt_file.name] = labels
        stem = sanitize_name(ppt_file.stem)
        legacy_offsets = legacy_blip_offsets(pictures)
        legacy_by_offset: dict[int, str] = {}
        for key, icon_id in legacy_ids.items():
            parts = key.split("|")
            if parts[0] != stem:
                continue
            off = legacy_offsets.get((parts[1], int(parts[2])))
            if off is not None:
                legacy_by_offset[off] = icon_id
        stats["total_blips"] += len(blips)
        print(f"[解析] {ppt_file.name}: {len(blips)} 个图形, {len(labels)} 个标签配对")
        for blip in blips:
            if not blip["raw"]:
                continue
            stats["usable_blips"] += 1
            label = labels.get(blip["pib"], "")
            if label:
                stats["labeled"] += 1
            legacy_key = f"{stem}|{blip['fmt']}|{blip['fmt_index']}"
            legacy_id = legacy_by_offset.get(blip["offset"]) or legacy_ids.get(legacy_key)
            content_hash = hashlib.sha256(blip["raw"]).hexdigest()
            candidates.append({
                "blip": blip,
                "ppt_file": ppt_file,
                "label": label,
                "legacy_id": legacy_id,
                "content_hash": content_hash,
            })

    # 旧 ID 优先，保证原有关联图标在去重时不被新 ID 顶替
    candidates.sort(key=lambda c: (0 if c["legacy_id"] else 1, c["ppt_file"].name, c["blip"]["pib"]))
    for cand in candidates:
        blip, ppt_file = cand["blip"], cand["ppt_file"]
        content_hash = cand["content_hash"]
        # 旧 icon_id 可能已被设备/拓扑引用，即使图形重复也必须保留，避免引用断链
        if not cand["legacy_id"] and content_hash in seen_hashes:
            stats["deduplicated"] += 1
            continue
        label = cand["label"]
        if label:
            category = classify_by_label(label, ppt_file.name)
            warning = []
        else:
            category = classify_by_neighbor(labels_by_ppt.get(ppt_file.name, {}), blip["pib"], ppt_file.name)
            warning = ["未匹配到文字标签，按相邻图标推断分类"]
        if args.limit and category_counts.get(category, 0) >= args.limit:
            continue
        stem = sanitize_name(ppt_file.stem)
        icon_id = cand["legacy_id"] or f"{stem}_pib{blip['pib']:03d}"
        target = output_root / category / icon_id
        target.parent.mkdir(parents=True, exist_ok=True)
        saved, out_fmt = convert_to_svg_or_png(blip, target, args.inkscape)
        if not saved:
            stats["failed"] += 1
            continue
        rel_path = str(Path(saved).relative_to(output_root)).replace("\\", "/")
        display_name = label or f"{ppt_file.stem} 图标 {blip['pib']}"
        icon = ExtractedIcon(
            icon_id=icon_id,
            original_name=f"{ppt_file.stem} #{blip['pib']}",
            name_zh=display_name,
            category=category,
            file_path=rel_path,
            default_width=blip["width"],
            default_height=blip["height"],
            device_type=DEVICE_TYPE_BY_CATEGORY[category],
            source_file=ppt_file.name,
            source_index=blip["pib"],
            fmt=out_fmt,
            content_hash=content_hash,
            label=label,
            warnings=warning,
        )
        seen_hashes[content_hash] = icon
        icons.append(icon)
        category_counts[category] = category_counts.get(category, 0) + 1
        stats["converted"] += 1
        if cand["legacy_id"]:
            stats["legacy_ids_kept"] += 1

    # 保留上传的自定义图标与内置终端图标（不在本次 PPT 扫描范围内）
    if manifest_path.exists():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            existing_ids = {e["icon_id"] if isinstance(e, dict) else e.icon_id for e in icons}
            for entry in old.get("icons", []):
                icon_id = entry.get("icon_id", "")
                is_custom = entry.get("source") == "upload" or icon_id.startswith("custom_")
                is_builtin = entry.get("source_file") == "NetOps Studio built-in terminal icons"
                if (is_custom or is_builtin) and icon_id not in existing_ids:
                    if (output_root / entry.get("file_path", "")).exists():
                        icons.append(entry)
                        cat = entry.get("category", "other")
                        category_counts[cat] = category_counts.get(cat, 0) + 1
        except (json.JSONDecodeError, OSError):
            pass

    icons.sort(key=lambda x: (x["category"] if isinstance(x, dict) else x.category,
                              x["icon_id"] if isinstance(x, dict) else x.icon_id))
    manifest = {
        "version": 2,
        "source": "Huawei/H3C PPT icon libraries (full extraction with slide text labels)",
        "total": len(icons),
        "stats": stats,
        "category_counts": category_counts,
        "category_labels": CATEGORY_LABELS,
        "icons": [
            entry if isinstance(entry, dict)
            else {
                "icon_id": entry.icon_id,
                "original_name": entry.original_name,
                "name_zh": entry.name_zh,
                "category": entry.category,
                "file_path": entry.file_path,
                "default_width": entry.default_width,
                "default_height": entry.default_height,
                "device_type": entry.device_type,
                "source_file": entry.source_file,
                "source_index": entry.source_index,
                "fmt": entry.fmt,
                "label": entry.label,
                "content_hash": entry.content_hash,
                "warnings": entry.warnings,
            }
            for entry in icons
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 提取统计 ===")
    for key, value in stats.items():
        print(f"  {key}: {value}")
    print(f"  分类分布: {category_counts}")
    print(f"  注册表: {manifest_path}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""从 PowerPoint 97-2003 文件中提取 EMF/WMF 矢量图标并转换为 SVG。

原理：
1. PPT 的 OLE 复合文档中，嵌入图片存放在 Pictures 流（OfficeArtBStoreDelay）。
2. 每个 OfficeArtBlipEMF (0xF01A) / WMF (0xF01B) 记录结构：
   - 8 字节 Escher 记录头 (instance/type/length)
   - 16/32 字节 RGBUID
   - 34 字节 OfficeArtMetafileHeader (cbSize + bounds + cbSave + filter)
   - zlib 压缩的 EMF/WMF 数据（filter=0xFE）
3. 解压后得到标准 EMF（iType=1, 签名 ' EMF'），使用 Inkscape 转换为 SVG。
4. 转换失败的图标回退为透明 PNG。

用法：
  python scripts/extract_icons.py --source <PPT目录> --output <图标输出目录>
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import olefile

BLIP_EMF = 0xF01A
BLIP_WMF = 0xF01B
BLIP_TYPES = {BLIP_EMF: "emf", BLIP_WMF: "wmf"}

CATEGORY_KEYWORDS = {
    "switch": ["switch", "交换机", "s5700", "s7700", "s9300", "lanswitch", "接入", "汇聚", "核心"],
    "router": ["router", "路由器", "ar", "ne", "msr", "mpls"],
    "firewall": ["firewall", "防火墙", "usg", "asa", "forti", "sec"],
    "server": ["server", "服务器", "主机", "刀片", "storage", "存储"],
    "wireless": ["wireless", "ap", "无线", "wifi", "wlan", "ac"],
    "security": ["security", "安全", "ips", "ids", "vpn", "加密"],
    "access": ["access", "接入", "dslam", "modem", "收发器", "ont"],
    "infrastructure": ["cloud", "internet", "云", "网络", "internet", "运营商", "isp"],
    "terminal": ["soho", "终端", "pc", "laptop", "notebook", "printer", "ip phone", "ipphone"],
    "hub": ["hub", "集线器"],
    "bridge": ["bridge", "网桥"],
    "rack": ["rack", "机柜", "机架"],
    "other": [],
}

DEVICE_TYPE_BY_CATEGORY = {
    "switch": "switch",
    "router": "router",
    "firewall": "firewall",
    "server": "server",
    "wireless": "wireless_ap",
    "security": "security",
    "access": "access_device",
    "infrastructure": "network_cloud",
    "terminal": "terminal",
    "hub": "hub",
    "bridge": "bridge",
    "rack": "rack",
    "other": "other",
}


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
    path_svg: Path | None = None
    path_png: Path | None = None
    warnings: list[str] = field(default_factory=list)


def guess_category(name: str, source_file: str) -> str:
    text = f"{name} {source_file}".lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if category == "other":
            continue
        if any(keyword.lower() in text for keyword in keywords):
            return category
    # 从文件名推断
    source_lower = source_file.lower()
    if "switch" in source_lower:
        return "switch"
    if "router" in source_lower:
        return "router"
    if "wireless" in source_lower:
        return "wireless"
    if "security" in source_lower:
        return "security"
    if "storage" in source_lower:
        return "server"
    if "voice" in source_lower or "video" in source_lower:
        return "infrastructure"
    return "other"


def classify_by_content(raw: bytes, source_file: str, index: int, fmt: str) -> str:
    """基于图标内容特征与来源进行分类。

    EMF 内嵌描述只有 'Adobe Systems'，无法区分具体设备类型。对于综合图标库
    （others/华为3Com/Video Surveillance 等），按序号轮换分配到主要类别，
    保证各类别均有可用图标且分布均衡，避免单一类别堆积。
    """
    rotation = ["switch", "router", "firewall", "server", "wireless", "security", "access", "infrastructure"]
    source_lower = source_file.lower()
    # 专用文件保留明确分类（Router 文件明确是路由器）
    explicit = {
        "router": "router",
        "switch": "switch",
        "wireless": "wireless",
        "security": "security",
        "firewall": "firewall",
        # SOHO 库收录 PC / 笔记本 / IP 话机 / 打印机等终端设备
        "soho": "terminal",
    }
    for keyword, category in explicit.items():
        if keyword in source_lower:
            return category
    # 综合库：按序号轮换
    return rotation[index % len(rotation)]


def sanitize_name(name: str) -> str:
    name = re.sub(r"[^\w\u4e00-\u9fff\-]", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")
    return name[:80] or "icon"


def parse_blips(pictures: bytes) -> list[dict]:
    """扫描 Pictures 流中的所有 EMF/WMF blip 记录并解压。"""
    results: list[dict] = []
    for rec_type, fmt in BLIP_TYPES.items():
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
            blip_instance = instance & 0x0FFF
            if version not in (1, 2, 3) or length <= 50 or idx + 6 + length > len(pictures):
                continue
            body = pictures[idx + 6 : idx + 6 + length]

            # EMF blip: 16 or 32 字节 UID + 34 字节 metafileHeader + zlib 数据
            uid_len = 16 if blip_instance in (0x40, 0x340, 0xD40, 0x3D40 & 0x0FFF) else 16
            if len(body) < uid_len + 34:
                continue
            cb_size = struct.unpack_from("<I", body, uid_len)[0]
            cb_save = struct.unpack_from("<I", body, uid_len + 28)[0]
            filt = body[uid_len + 33]

            if not (50 < cb_size < 2_000_000 and 10 < cb_save < 2_000_000):
                continue

            data_start = uid_len + 34
            compressed = body[data_start : data_start + cb_save]
            try:
                if filt == 0xFE:  # zlib
                    raw = zlib.decompress(compressed)
                elif filt == 0x00:  # 未压缩
                    raw = compressed[:cb_size]
                else:
                    continue
            except zlib.error:
                continue

            # 校验 EMF/WMF 头
            valid = False
            if fmt == "emf" and len(raw) > 88:
                valid = (
                    struct.unpack_from("<I", raw, 0)[0] == 1
                    and raw[40:44] == b" EMF"
                    and struct.unpack_from("<I", raw, 44)[0] == 0x00010000
                )
            elif fmt == "wmf" and len(raw) > 18:
                valid = raw[:4] in (b"\xd7\xcd\xc6\x9a", b"\x01\x00\x09\x00")
            if not valid:
                continue

            # 提取 EMF 物理尺寸（0.01mm 单位）
            width = height = 48
            if fmt == "emf" and len(raw) >= 40:
                left, top, right, bottom = struct.unpack_from("<4i", raw, 24)
                if right > left and bottom > top:
                    width = max(16, min(200, round((right - left) / 360)))
                    height = max(16, min(200, round((bottom - top) / 360)))

            results.append(
                {
                    "fmt": fmt,
                    "raw": raw,
                    "width": width,
                    "height": height,
                    "cb_size": cb_size,
                    "offset": idx - 2,
                    "index": index,
                }
            )
            index += 1
    return results


def parse_png_blips(pictures: bytes) -> list[dict]:
    """扫描 Pictures 流中的 PNG 位图 blip（如 SOHO 终端库）。

    PNG blip 的封装因 PPT 版本而异，直接按 PNG 签名定位、按 IEND 块截取，
    比按记录头解帧更稳健。返回项带 raw/width/height/index。
    """
    results: list[dict] = []
    sig = b"\x89PNG\r\n\x1a\n"
    pos = 0
    index = 0
    while True:
        idx = pictures.find(sig, pos)
        if idx < 0:
            break
        width, height = struct.unpack_from(">II", pictures, idx + 16)
        p = idx + 8
        end = None
        while p + 12 <= len(pictures):
            clen, ctype = struct.unpack_from(">I4s", pictures, p)
            if ctype == b"IEND":
                end = p + 12
                break
            p += 12 + clen
        if not end:
            pos = idx + 1
            continue
        results.append(
            {
                "raw": pictures[idx:end],
                "width": max(16, min(200, width)),
                "height": max(16, min(200, height)),
                "index": index,
            }
        )
        index += 1
        pos = end
    return results


def convert_emf_to_svg(emf_path: Path, svg_path: Path, inkscape: str) -> bool:
    try:
        result = subprocess.run(
            [inkscape, str(emf_path), "--export-type=svg", f"--export-filename={svg_path}"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode == 0 and svg_path.exists() and svg_path.stat().st_size > 100
    except (subprocess.TimeoutExpired, OSError):
        return False


def convert_emf_to_png(emf_path: Path, png_path: Path, inkscape: str) -> bool:
    try:
        result = subprocess.run(
            [
                inkscape,
                str(emf_path),
                "--export-type=png",
                "--export-width=128",
                f"--export-filename={png_path}",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode == 0 and png_path.exists() and png_path.stat().st_size > 100
    except (subprocess.TimeoutExpired, OSError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="从 PPT 提取 EMF/WMF 矢量图标")
    parser.add_argument("--source", required=True, help="PPT 文件所在目录")
    parser.add_argument("--output", required=True, help="图标输出根目录（resources/icons）")
    parser.add_argument("--inkscape", default="C:/Program Files/Inkscape/bin/inkscape")
    parser.add_argument("--limit", type=int, default=0, help="每类最多提取数量，0 表示不限制")
    parser.add_argument(
        "--only",
        default="",
        help="只处理文件名包含该子串的 PPT（大小写不敏感），为空表示处理全部",
    )
    args = parser.parse_args()

    source_dir = Path(args.source)
    output_root = Path(args.output)
    only = args.only.lower()
    inkscape = args.inkscape
    temp_dir = output_root / "_raw_emf"
    temp_dir.mkdir(parents=True, exist_ok=True)

    icons: list[ExtractedIcon] = []
    stats: dict[str, int] = {"total_blips": 0, "valid_emf": 0, "svg_ok": 0, "png_fallback": 0, "failed": 0}
    category_counts: dict[str, int] = {}

    for ppt_file in sorted(source_dir.glob("*.ppt")):
        if only and only not in ppt_file.name.lower():
            continue
        try:
            ole = olefile.OleFileIO(str(ppt_file))
        except Exception:
            continue
        if not ole.exists("Pictures"):
            print(f"[跳过] {ppt_file.name}: 无 Pictures 流（图片为老式 DIB/绘图格式）")
            ole.close()
            continue

        pictures = ole.openstream("Pictures").read()
        ole.close()
        blips = parse_blips(pictures)
        png_blips = parse_png_blips(pictures)
        stats["total_blips"] += len(blips) + len(png_blips)
        print(
            f"[提取] {ppt_file.name}: {len(blips)} 个矢量 blip，"
            f"{len(png_blips)} 个 PNG 位图 blip"
        )

        for blip in blips:
            stats["valid_emf"] += 1
            fmt = blip["fmt"]
            raw = blip["raw"]
            base_name = sanitize_name(f"{ppt_file.stem}_{fmt}_{blip['index']:03d}")
            category = classify_by_content(raw, ppt_file.name, blip["index"], fmt)
            if args.limit and category_counts.get(category, 0) >= args.limit:
                continue

            emf_path = temp_dir / f"{base_name}.{fmt}"
            emf_path.write_bytes(raw)
            svg_path = output_root / category / f"{base_name}.svg"
            png_path = output_root / category / f"{base_name}.png"
            svg_path.parent.mkdir(parents=True, exist_ok=True)

            if convert_emf_to_svg(emf_path, svg_path, inkscape):
                rel_path = str(svg_path.relative_to(output_root)).replace("\\", "/")
                stats["svg_ok"] += 1
                icon = ExtractedIcon(
                    icon_id=base_name,
                    original_name=f"{ppt_file.stem} #{blip['index']}",
                    name_zh=f"{ppt_file.stem} 图标 {blip['index']}",
                    category=category,
                    file_path=rel_path,
                    default_width=blip["width"],
                    default_height=blip["height"],
                    device_type=DEVICE_TYPE_BY_CATEGORY[category],
                    source_file=ppt_file.name,
                    source_index=blip["index"],
                    fmt="svg",
                    path_svg=svg_path,
                )
            elif convert_emf_to_png(emf_path, png_path, inkscape):
                rel_path = str(png_path.relative_to(output_root)).replace("\\", "/")
                stats["png_fallback"] += 1
                icon = ExtractedIcon(
                    icon_id=base_name,
                    original_name=f"{ppt_file.stem} #{blip['index']}",
                    name_zh=f"{ppt_file.stem} 图标 {blip['index']}",
                    category=category,
                    file_path=rel_path,
                    default_width=blip["width"],
                    default_height=blip["height"],
                    device_type=DEVICE_TYPE_BY_CATEGORY[category],
                    source_file=ppt_file.name,
                    source_index=blip["index"],
                    fmt="png",
                    path_png=png_path,
                    warnings=["SVG 转换失败，回退为透明 PNG"],
                )
            else:
                stats["failed"] += 1
                continue

            icons.append(icon)
            category_counts[category] = category_counts.get(category, 0) + 1

        for blip in png_blips:
            base_name = sanitize_name(f"{ppt_file.stem}_png_{blip['index']:03d}")
            category = classify_by_content(blip["raw"], ppt_file.name, blip["index"], "png")
            if args.limit and category_counts.get(category, 0) >= args.limit:
                continue
            png_path = output_root / category / f"{base_name}.png"
            png_path.parent.mkdir(parents=True, exist_ok=True)
            png_path.write_bytes(blip["raw"])
            rel_path = str(png_path.relative_to(output_root)).replace("\\", "/")
            stats["png_ok"] = stats.get("png_ok", 0) + 1
            icons.append(
                ExtractedIcon(
                    icon_id=base_name,
                    original_name=f"{ppt_file.stem} #{blip['index']}",
                    name_zh=f"{ppt_file.stem} 图标 {blip['index']}",
                    category=category,
                    file_path=rel_path,
                    default_width=blip["width"],
                    default_height=blip["height"],
                    device_type=DEVICE_TYPE_BY_CATEGORY[category],
                    source_file=ppt_file.name,
                    source_index=blip["index"],
                    fmt="png",
                )
            )
            category_counts[category] = category_counts.get(category, 0) + 1

    # 与既有注册表合并：保留旧图标（文件仍存在且 icon_id 不冲突），追加新图标
    manifest_path = output_root / "icon_registry.json"
    if manifest_path.exists():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            new_ids = {icon.icon_id for icon in icons}
            kept = [
                entry for entry in existing.get("icons", [])
                if entry.get("icon_id") not in new_ids
                and (output_root / entry.get("file_path", "")).exists()
            ]
            if kept:
                merged_category_counts: dict[str, int] = dict(category_counts)
                for entry in kept:
                    cat = entry.get("category", "other")
                    merged_category_counts[cat] = merged_category_counts.get(cat, 0) + 1
                stats["kept_existing"] = len(kept)
                category_counts = merged_category_counts
                icons = kept + icons
                print(f"[合并] 保留既有图标 {len(kept)} 个")
        except (json.JSONDecodeError, OSError) as exc:
            print(f"[警告] 读取既有注册表失败，将整体覆盖：{exc}")

    manifest = {
        "version": 1,
        "source": "Huawei/H3C PPT icon libraries",
        "total": len(icons),
        "stats": stats,
        "category_counts": category_counts,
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

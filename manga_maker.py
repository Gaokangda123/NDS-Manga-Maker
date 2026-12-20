import concurrent.futures
import glob
import io
import json
import os
import posixpath
import random
import re
import struct
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import xml.etree.ElementTree as ET
import zipfile
import numpy as np
from PIL import Image, ImageTk

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

IMG_EXTS = {
    ".jpg", ".jpeg", ".png", ".bmp", ".webp",
    ".tiff", ".tif", ".gif", ".avif", ".heic",
}

# SELECT 固定用于跳转菜单，START 固定用于放大镜锁定模式，均不参与自定义映射
NDS_KEYS = {
    "方向键 上 (UP)": 1 << 6,
    "方向键 下 (DOWN)": 1 << 7,
    "方向键 左 (LEFT)": 1 << 5,
    "方向键 右 (RIGHT)": 1 << 4,
    "A 键": 1 << 0,
    "B 键": 1 << 1,
    "X 键": 1 << 10,
    "Y 键": 1 << 11,
    "L 肩键": 1 << 9,
    "R 肩键": 1 << 8,
}

HELP_TABS = [
    (
        "1. 图源导入规则",
        """【支持以下多种图源，无需手动重命名为 0001】

1. 任意命名的章节文件夹（多话合集）
点击【导入文件夹】，选中包含“第1话”、“第2话”、“Ch.03”等任意命名子文件夹的目录，软件会按自然顺序自动排序，打包时在后台自动映射为掌机所需的 0001、0002。

2. 单层图片文件夹（单卷/单话）
如果文件夹里直接放了一两百张漫画图片、没有子文件夹，直接选中它即可，软件会自动识别为 1 个章节直接打包。

3. 直接导入 PDF / ZIP / CBZ / EPUB 文件
点击【添加 PDF / ZIP / CBZ / EPUB】，可单选或多选对应文件，每个文件自动作为一个独立章节加入列表（EPUB 适合图片型/固定版式漫画）。

4. 包含多个 PDF / ZIP / EPUB 的文件夹
点击【导入文件夹】选中存放了多个漫画文件的目录，软件会自动将里面的每个文件识别为一话。

【章节列表微调】
• 列表会实时显示识别到的所有章节和页数。
• 可选中任意章节点击【上移】【下移】【移除】调整最终打包顺序。
• 单卷最多支持 256 个章节。

【封面图标（icon）】
• 若所选文件夹根目录存在 icon.jpg / icon.png，软件会自动识别填入；也可手动点击【浏览...】选择任意图片。"""
    ),
    (
        "2. 界面选项说明",
        """【1. 输出与机型设置】
• 输出保存位置：生成后的 .nds 文件存放路径（自动记忆）。
• 输出文件名：最终生成的 ROM 文件名，自动补全 .nds 后缀。
• NDS菜单标题：在掌机游戏列表里显示的标题（支持中英文，用 / 换行，最多 3 行）。
• 目标机型：
  - DSi / DSi LL（1024×768 超清）：需 16MB 内存，支持 5 档缩放（1.5x~4.0x），不可在 NDSL 上运行。
  - NDSL / 饭盒（768×576 高清）：适配 4MB 内存，支持 4 档缩放（1.5x~3.0x），DSi 兼容运行。

【2. 切白边与跨页拆分】
• 开启自动裁切漫画白边：自动识别并切除扫描漫画四周白边。
• 自动拆分跨页（日漫先右后左）：自动检测横向双页合图（宽 > 高），先取右半页、再取左半页拆分为两张单页。
• 🔍 预览裁切效果：支持从文件夹、ZIP、EPUB 或 PDF 中随机抽样一页，并排对比裁切前后的画面与分辨率。

【3. 多线程与配置记忆】
• 内置 CPU 多线程并行转码，大幅提升大卷漫画与 PDF 的生成速度。
• 自动在同级目录保存 config.json，下次打开自动恢复上次的所有偏好设置。"""
    ),
    (
        "3. 掌机操作指南",
        """【一、握持姿势与常规触控模式】
将 NDS / DSi 像看实体书一样【逆时针旋转 90° 竖着拿】：
• 右屏（下屏/触控屏）：显示当前页整页缩略图，同时作为触控放大区。
• 左屏（上屏）：平时显示“下一页”预览；当触控笔按住右屏时，实时显示高清放大画面。
• 按住右屏的同时按【放大/缩小】键可实时切换倍率：
  - DSi 模式：1.5x / 2.0x / 2.5x / 3.0x / 4.0x（5 档）
  - NDSL 模式：1.5x / 2.0x / 2.5x / 3.0x（4 档）

【二、放大镜锁定模式（按 START 键开关）】
无需一直按住触控屏，解放双手、单手也能看：
• 十字键：按视觉方向平滑移动放大视野（长按连续移动）。
• L 键 / R 键：下一页 / 上一页（翻页后视野自动归位到新页右上角阅读起点）。
• A 键 / B 键：放大 / 缩小倍率。
• X 键 / Y 键：加快 / 减慢视野移动速度（慢 / 中 / 快 3 档，默认中速）。
• 触控屏：锁定状态下依然可以直接点按右屏快速定位，松手后继续保持锁定。
• 再次按 START 键：退出锁定模式，恢复常规触控预览。

【三、跨话无缝翻页与断点续读】
• 跨话无缝翻页：本话最后一页按“下一页”自动进入下一话第 1 页；本话第 1 页按“上一页”自动回到上一话最后一页。
• 自动记忆进度：翻页或跳页时，自动在 .nds 同级目录生成同名的 .pos 极小进度文件，下次打开直接续读上次那一页。

【四、章节/页码快速跳转（SELECT 键）】
阅读时按 SELECT 键，左屏弹出竖屏正向菜单：
• 方向键 UP / DOWN：页码 ±1
• 方向键 LEFT / RIGHT：页码 ±10
• L / R 键：切换上一话 / 下一话
• A 键：确认跳转；B 键 或 SELECT 键：取消返回

【五、合盖熄屏休眠】
阅读中途直接合上掌机盖子即可自动熄屏进入低功耗休眠，开盖立刻亮屏继续看。"""
    ),
    (
        "4. 常见问题",
        """Q1：SD 卡里多出来的 .pos 文件是什么？
A：这是断点续读的进度记录文件（仅几个字节），每卷漫画独立保存。如果想重置某卷的阅读进度，直接删除对应的 .pos 文件即可。

Q2：导入 PDF 时提示缺少 PyMuPDF？
A：如果你是直接运行 .py 源码，请在命令行执行 pip install pymupdf 后重启软件；单文件 .exe 发行版已内置该引擎，无需安装。

Q3：导入 EPUB 没有识别出页面？
A：仅支持图片型或固定版式漫画 EPUB；加密或纯文字流式 EPUB 会被自动跳过。

Q4：在 NDSL 上打开黑屏、白屏或报错？
A：请确认打包时“目标机型”是否误选了 DSi。DSi 版需要 16MB 内存，在只有 4MB 内存的 NDSL 上无法运行，重新选“NDSL / 饭盒”生成即可。"""
    ),
]


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_template_path(tpl_name: str) -> str:
    ext_path = os.path.join(get_app_dir(), "templates", tpl_name)
    if os.path.isfile(ext_path):
        return ext_path
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        int_path = os.path.join(sys._MEIPASS, "templates", tpl_name)
        if os.path.isfile(int_path):
            return int_path
    return ext_path


def natural_sort_key(text: str):
    name = os.path.basename(text)
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def is_img_name(name: str) -> bool:
    base = os.path.basename(name)
    if base.startswith(".") or base.startswith("__"):
        return False
    ext = os.path.splitext(base)[1].lower()
    return ext in IMG_EXTS


def scan_zip_chapter(zip_path: str):
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = [
            m for m in zf.namelist()
            if not m.endswith("/") and "__MACOSX" not in m and is_img_name(m)
        ]
    members.sort(key=natural_sort_key)
    if not members:
        return None
    return {
        "name": os.path.splitext(os.path.basename(zip_path))[0],
        "type": "zip",
        "path": zip_path,
        "items": members,
        "pages": len(members),
    }


def scan_epub_chapter(epub_path: str):
    ordered_members = []
    fallback_members = []

    with zipfile.ZipFile(epub_path, "r") as zf:
        names = [
            m for m in zf.namelist()
            if not m.endswith("/") and "__MACOSX" not in m
        ]
        fallback_members = sorted(
            (m for m in names if is_img_name(m)),
            key=natural_sort_key,
        )

        try:
            container_xml = ET.fromstring(zf.read("META-INF/container.xml"))
            rootfile = container_xml.find(".//{*}rootfile")
            opf_path = rootfile.attrib.get("full-path", "") if rootfile is not None else ""
            if opf_path and opf_path in names:
                opf_dir = posixpath.dirname(opf_path)
                opf_xml = ET.fromstring(zf.read(opf_path))

                manifest = {}
                for item in opf_xml.findall(".//{*}manifest/{*}item"):
                    item_id = item.attrib.get("id", "")
                    href = item.attrib.get("href", "")
                    media_type = item.attrib.get("media-type", "").lower()
                    if item_id and href:
                        full_href = (
                            posixpath.normpath(posixpath.join(opf_dir, href))
                            if opf_dir
                            else posixpath.normpath(href)
                        )
                        manifest[item_id] = (full_href, media_type)

                seen = set()
                for itemref in opf_xml.findall(".//{*}spine/{*}itemref"):
                    idref = itemref.attrib.get("idref", "")
                    if idref not in manifest:
                        continue
                    href, media_type = manifest[idref]
                    if media_type.startswith("image/") and href in names and href not in seen:
                        ordered_members.append(href)
                        seen.add(href)

                if not ordered_members:
                    for href, media_type in manifest.values():
                        if (media_type.startswith("image/") or is_img_name(href)) and href in names and href not in seen:
                            ordered_members.append(href)
                            seen.add(href)
                    ordered_members.sort(key=natural_sort_key)
        except Exception:
            ordered_members = []

    members = ordered_members or fallback_members
    if not members:
        return None
    return {
        "name": os.path.splitext(os.path.basename(epub_path))[0],
        "type": "epub",
        "path": epub_path,
        "items": members,
        "pages": len(members),
    }


def scan_pdf_chapter(pdf_path: str):
    if not HAS_FITZ:
        raise RuntimeError("未安装 PyMuPDF 库，无法读取 PDF！\n请在命令行运行：pip install pymupdf")
    with fitz.open(pdf_path) as doc:
        n = len(doc)
    if n == 0:
        return None
    return {
        "name": os.path.splitext(os.path.basename(pdf_path))[0],
        "type": "pdf",
        "path": pdf_path,
        "items": list(range(n)),
        "pages": n,
    }


def scan_dir_chapters(folder: str):
    chapters = []
    entries = sorted(os.listdir(folder), key=natural_sort_key)

    # 1. 扫描子文件夹
    for entry in entries:
        full = os.path.join(folder, entry)
        if os.path.isdir(full) and not entry.startswith("."):
            imgs = sorted(
                (os.path.join(full, f) for f in os.listdir(full)
                 if os.path.isfile(os.path.join(full, f)) and is_img_name(f)),
                key=natural_sort_key,
            )
            if imgs:
                chapters.append({
                    "name": entry,
                    "type": "dir",
                    "path": full,
                    "items": imgs,
                    "pages": len(imgs),
                })

    # 2. 扫描根目录下的 PDF / ZIP / CBZ / EPUB 文件
    for entry in entries:
        full = os.path.join(folder, entry)
        if not os.path.isfile(full):
            continue
        ext = os.path.splitext(entry)[1].lower()
        if ext in (".zip", ".cbz"):
            ch = scan_zip_chapter(full)
            if ch:
                chapters.append(ch)
        elif ext == ".epub":
            ch = scan_epub_chapter(full)
            if ch:
                chapters.append(ch)
        elif ext == ".pdf":
            ch = scan_pdf_chapter(full)
            if ch:
                chapters.append(ch)

    # 3. 检查根目录是否直接存放了图片（单层图片文件夹）
    if not chapters:
        imgs = sorted(
            (os.path.join(folder, f) for f in entries
             if os.path.isfile(os.path.join(folder, f))
             and is_img_name(f)
             and not os.path.splitext(f)[0].lower() == "icon"),
            key=natural_sort_key,
        )
        if imgs:
            chapters.append({
                "name": os.path.basename(folder.rstrip("\\/")) or "Chapter1",
                "type": "dir",
                "path": folder,
                "items": imgs,
                "pages": len(imgs),
            })

    return chapters


def load_chapter_page_image(chap: dict, item) -> Image.Image:
    ctype = chap["type"]
    if ctype == "dir":
        with Image.open(item) as im:
            return im.convert("RGB")
    elif ctype in ("zip", "epub"):
        with zipfile.ZipFile(chap["path"], "r") as zf:
            data = zf.read(item)
        with Image.open(io.BytesIO(data)) as im:
            return im.convert("RGB")
    elif ctype == "pdf":
        with fitz.open(chap["path"]) as doc:
            page = doc[item]
            rect = page.rect
            long_edge = max(rect.width, rect.height, 1.0)
            zoom = max(1.5, min(3.0, 1600.0 / long_edge))
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    raise ValueError(f"未知图源类型：{ctype}")


def crc16_nds(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc >> 1) ^ 0xA001) if (crc & 1) else (crc >> 1)
    return crc


def auto_crop_white_margins(img, enable, threshold, content_ratio, padding, max_ratio):
    if not enable:
        return img

    gray = np.array(img.convert("L"))
    h, w = gray.shape

    margin_x = max(2, int(w * 0.01))
    margin_y = max(2, int(h * 0.01))
    inner = gray[margin_y:h - margin_y, margin_x:w - margin_x]

    dark = inner < threshold
    row_has_content = dark.mean(axis=1) > content_ratio
    col_has_content = dark.mean(axis=0) > content_ratio

    if not np.any(row_has_content) or not np.any(col_has_content):
        return img

    y_min, y_max = np.where(row_has_content)[0][[0, -1]]
    x_min, x_max = np.where(col_has_content)[0][[0, -1]]

    left = max(0, x_min + margin_x - padding)
    right = min(w, x_max + margin_x + 1 + padding)
    top = max(0, y_min + margin_y - padding)
    bottom = min(h, y_max + margin_y + 1 + padding)

    max_x = int(w * max_ratio)
    max_y = int(h * max_ratio)
    left = min(left, max_x)
    right = max(right, w - max_x)
    top = min(top, max_y)
    bottom = max(bottom, h - max_y)

    if right <= left or bottom <= top:
        return img
    return img.crop((left, top, right, bottom))


def img_to_rgb555_bytes(img, w, h) -> bytes:
    ow, oh = img.size
    ratio = min(w / ow, h / oh)
    nw, nh = int(ow * ratio), int(oh * ratio)
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(resized, ((w - nw) // 2, (h - nh) // 2))
    arr = np.array(canvas, dtype=np.uint32)
    r = arr[:, :, 0] * 31 // 255
    g = arr[:, :, 1] * 31 // 255
    b = arr[:, :, 2] * 31 // 255
    rgb555 = r | (g << 5) | (b << 10) | (1 << 15)
    return rgb555.astype("<u2").tobytes()


def build_nds_icon(img_path: str):
    img = Image.open(img_path).convert("RGB")
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    img = img.crop((left, top, left + side, top + side))
    img = img.resize((32, 32), Image.Resampling.LANCZOS)

    q = img.quantize(colors=15, method=Image.Quantize.MEDIANCUT)
    raw_pal = q.getpalette() or []
    pal_bytes = bytearray(struct.pack("<H", 0))
    for i in range(15):
        r = raw_pal[i * 3] if i * 3 + 2 < len(raw_pal) else 0
        g = raw_pal[i * 3 + 1] if i * 3 + 2 < len(raw_pal) else 0
        b = raw_pal[i * 3 + 2] if i * 3 + 2 < len(raw_pal) else 0
        c15 = (r * 31 // 255) | ((g * 31 // 255) << 5) | ((b * 31 // 255) << 10)
        pal_bytes.extend(struct.pack("<H", c15))

    pixels = list(q.getdata())
    tile_bytes = bytearray()
    for ty in range(4):
        for tx in range(4):
            for y in range(8):
                for x in range(0, 8, 2):
                    p0 = pixels[(ty * 8 + y) * 32 + (tx * 8 + x)] + 1
                    p1 = pixels[(ty * 8 + y) * 32 + (tx * 8 + x + 1)] + 1
                    tile_bytes.append((p0 & 0x0F) | ((p1 & 0x0F) << 4))
    return bytes(tile_bytes), bytes(pal_bytes)


def align_up(val: int, align: int) -> int:
    return (val + align - 1) & ~(align - 1)


def patch_banner(rom: bytearray, icon_path: str, nds_title: str):
    banner_off = struct.unpack_from("<I", rom, 0x68)[0]
    if banner_off == 0:
        return
    ver = struct.unpack_from("<H", rom, banner_off)[0]
    banner_len = {0x0001: 0x840, 0x0002: 0x940, 0x0003: 0xA40, 0x0103: 0x23C0}.get(ver, 0x840)
    banner = bytearray(rom[banner_off:banner_off + banner_len])

    if icon_path and os.path.isfile(icon_path):
        tiles, pal = build_nds_icon(icon_path)
        banner[0x020:0x220] = tiles
        banner[0x220:0x240] = pal

    title_text = nds_title.replace("/", "\n")
    encoded = title_text.encode("utf-16-le")[:254]
    slot = encoded + b"\x00" * (256 - len(encoded))

    for i in range(6):
        off = 0x240 + i * 0x100
        banner[off:off + 0x100] = slot
    if ver >= 0x0002 and len(banner) >= 0x940:
        banner[0x840:0x940] = slot
    if ver >= 0x0003 and len(banner) >= 0xA40:
        banner[0x940:0xA40] = slot

    struct.pack_into("<H", banner, 0x002, crc16_nds(banner[0x020:0x840]))
    if ver >= 0x0002 and len(banner) >= 0x940:
        struct.pack_into("<H", banner, 0x004, crc16_nds(banner[0x020:0x940]))
    if ver >= 0x0003 and len(banner) >= 0xA40:
        struct.pack_into("<H", banner, 0x006, crc16_nds(banner[0x020:0xA40]))
    if ver == 0x0103 and len(banner) >= 0x23C0:
        struct.pack_into("<H", banner, 0x008, crc16_nds(banner[0x1240:0x23C0]))

    rom[banner_off:banner_off + banner_len] = banner


def pack_nds_rom(template_path: str, out_path: str, root_files: list, chapters_data: list, icon_path: str, nds_title: str):
    with open(template_path, "rb") as f:
        rom = bytearray(f.read())

    pad_len = align_up(len(rom), 0x200) - len(rom)
    rom.extend(b"\x00" * pad_len)

    fnt_offset = len(rom)
    total_dirs = 1 + len(chapters_data)

    main_table = bytearray()
    sub_tables = bytearray()
    main_table_size = total_dirs * 8

    root_sub_off = main_table_size + len(sub_tables)
    main_table.extend(struct.pack("<IHH", root_sub_off, 0, total_dirs))

    for fname, _ in root_files:
        nb = fname.encode("ascii")
        sub_tables.append(len(nb))
        sub_tables.extend(nb)
    for idx, (chap_name, _) in enumerate(chapters_data, start=1):
        nb = chap_name.encode("ascii")
        sub_tables.append(0x80 | len(nb))
        sub_tables.extend(nb)
        sub_tables.extend(struct.pack("<H", 0xF000 + idx))
    sub_tables.append(0x00)

    file_id_cursor = len(root_files)
    all_files_bytes = [data for _, data in root_files]

    for chap_name, files in chapters_data:
        sub_off = main_table_size + len(sub_tables)
        main_table.extend(struct.pack("<IHH", sub_off, file_id_cursor, 0xF000))
        for fname, data in files:
            nb = fname.encode("ascii")
            sub_tables.append(len(nb))
            sub_tables.extend(nb)
            all_files_bytes.append(data)
            file_id_cursor += 1
        sub_tables.append(0x00)

    fnt_bytes = bytes(main_table + sub_tables)
    fnt_size = len(fnt_bytes)

    rom.extend(fnt_bytes)
    rom.extend(b"\x00" * (align_up(len(rom), 0x200) - len(rom)))

    fat_offset = len(rom)
    fat_size = len(all_files_bytes) * 8
    fat_bytes = bytearray()

    data_start = align_up(fat_offset + fat_size, 0x200)
    rom.extend(b"\x00" * (data_start - fat_offset))

    for data in all_files_bytes:
        start = len(rom)
        rom.extend(data)
        end = len(rom)
        fat_bytes.extend(struct.pack("<II", start, end))
        pad = align_up(end, 4) - end
        if pad:
            rom.extend(b"\x00" * pad)

    rom[fat_offset:fat_offset + fat_size] = fat_bytes

    total_rom_size = len(rom)
    cap = 0
    while (131072 << cap) < total_rom_size and cap < 20:
        cap += 1

    rom[0x14] = cap
    struct.pack_into("<I", rom, 0x40, fnt_offset)
    struct.pack_into("<I", rom, 0x44, fnt_size)
    struct.pack_into("<I", rom, 0x48, fat_offset)
    struct.pack_into("<I", rom, 0x4C, fat_size)
    struct.pack_into("<I", rom, 0x80, total_rom_size)

    patch_banner(rom, icon_path, nds_title)
    struct.pack_into("<H", rom, 0x15E, crc16_nds(bytes(rom[0x000:0x15E])))

    with open(out_path, "wb") as f:
        f.write(rom)


class MangaMakerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("NDS / DSi 漫画 ROM 本地制作工具 v1.2.0")
        self.root.geometry("740x860")
        self.root.resizable(False, False)

        self.app_dir = get_app_dir()
        self.config_path = os.path.join(self.app_dir, "config.json")
        self.chapters = []
        self.help_win = None
        self.preview_win = None
        self.preview_sample = None
        self.preview_tk_before = None
        self.preview_tk_after = None

        self.build_ui()
        self.load_config()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_ui(self):
        pad = {"padx": 10, "pady": 4}

        f_top = ttk.Frame(self.root)
        f_top.pack(fill="x", padx=10, pady=(6, 2))
        ttk.Label(
            f_top,
            text="支持任意文件夹 / PDF / ZIP / CBZ / EPUB · 多线程转码 · 掌机断点续读与放大锁定",
            foreground="#555555",
        ).pack(side="left")
        ttk.Button(f_top, text="📖 使用帮助 / 制作说明", command=self.open_help).pack(side="right")

        # 1. 图源与章节列表
        f_src = ttk.LabelFrame(self.root, text="1. 漫画图源与章节顺序（支持文件夹 / PDF / ZIP / CBZ / EPUB）")
        f_src.pack(fill="x", **pad)

        f_src_btn = ttk.Frame(f_src)
        f_src_btn.pack(fill="x", padx=8, pady=(4, 2))
        ttk.Button(f_src_btn, text="📂 导入文件夹（整卷/单话）", command=self.add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(f_src_btn, text="📄 添加 PDF / ZIP / CBZ / EPUB", command=self.add_files).pack(side="left", padx=(0, 6))
        self.lbl_chap_summary = ttk.Label(f_src_btn, text="当前：0 话，共 0 页", foreground="#333333")
        self.lbl_chap_summary.pack(side="right")

        f_list_wrap = ttk.Frame(f_src)
        f_list_wrap.pack(fill="x", padx=8, pady=(2, 6))

        scroll = ttk.Scrollbar(f_list_wrap)
        scroll.pack(side="right", fill="y")

        self.chap_listbox = tk.Listbox(f_list_wrap, height=5, yscrollcommand=scroll.set, activestyle="none")
        self.chap_listbox.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.chap_listbox.yview)

        f_order = ttk.Frame(f_list_wrap)
        f_order.pack(side="right", fill="y", padx=(6, 0))
        ttk.Button(f_order, text="上移", width=6, command=lambda: self.move_chapter(-1)).pack(pady=1)
        ttk.Button(f_order, text="下移", width=6, command=lambda: self.move_chapter(1)).pack(pady=1)
        ttk.Button(f_order, text="移除", width=6, command=self.remove_chapter).pack(pady=1)
        ttk.Button(f_order, text="清空", width=6, command=self.clear_chapters).pack(pady=1)

        # 2. 输出与机型设置
        f_basic = ttk.LabelFrame(self.root, text="2. 输出与机型设置")
        f_basic.pack(fill="x", **pad)

        self.var_out_dir = tk.StringVar(value=self.app_dir)
        self.var_icon = tk.StringVar()
        self.var_rom_name = tk.StringVar(value="MyComic-Vol01")
        self.var_nds_title = tk.StringVar(value="我的漫画/Vol.01")
        self.var_device = tk.StringVar(value="dsi")

        self._add_path_row(f_basic, 0, "输出保存位置：", self.var_out_dir, self.pick_out_dir)
        self._add_path_row(f_basic, 1, "封面图标(可选)：", self.var_icon, self.pick_icon)

        ttk.Label(f_basic, text="输出文件名：").grid(row=2, column=0, sticky="e", padx=5, pady=3)
        ttk.Entry(f_basic, textvariable=self.var_rom_name, width=24).grid(row=2, column=1, sticky="w", padx=5)
        ttk.Label(f_basic, text="NDS菜单标题：").grid(row=2, column=2, sticky="e", padx=5)
        ttk.Entry(f_basic, textvariable=self.var_nds_title, width=24).grid(row=2, column=3, sticky="w", padx=5)

        ttk.Label(f_basic, text="目标机型：").grid(row=3, column=0, sticky="e", padx=5, pady=4)
        f_dev = ttk.Frame(f_basic)
        f_dev.grid(row=3, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(f_dev, text="DSi / DSi LL（1024×768 超清 5档）", variable=self.var_device, value="dsi").pack(side="left", padx=5)
        ttk.Radiobutton(f_dev, text="NDSL / 饭盒（768×576 高清 4档）", variable=self.var_device, value="ndsl").pack(side="left", padx=5)

        # 3. 切白边与跨页拆分
        f_crop = ttk.LabelFrame(self.root, text="3. 自动切白边与跨页处理")
        f_crop.pack(fill="x", **pad)

        self.var_crop_enable = tk.BooleanVar(value=True)
        self.var_split_spread = tk.BooleanVar(value=False)
        self.var_threshold = tk.IntVar(value=220)
        self.var_max_crop = tk.IntVar(value=20)
        self.var_padding = tk.IntVar(value=4)

        ttk.Checkbutton(f_crop, text="开启自动裁切白边", variable=self.var_crop_enable).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=3)
        ttk.Checkbutton(f_crop, text="自动拆分跨页（宽>高时先右后左切分）", variable=self.var_split_spread).grid(row=0, column=2, columnspan=3, sticky="w", padx=8, pady=3)
        ttk.Button(f_crop, text="🔍 预览裁切效果", command=self.open_crop_preview).grid(row=0, column=5, sticky="e", padx=8, pady=3)

        ttk.Label(f_crop, text="白色阈值(180~250)：").grid(row=1, column=0, sticky="e", padx=5, pady=3)
        ttk.Spinbox(f_crop, from_=180, to=250, textvariable=self.var_threshold, width=6).grid(row=1, column=1, sticky="w")

        ttk.Label(f_crop, text="单边最大裁切(%)：").grid(row=1, column=2, sticky="e", padx=5, pady=3)
        ttk.Spinbox(f_crop, from_=5, to=35, textvariable=self.var_max_crop, width=6).grid(row=1, column=3, sticky="w")

        ttk.Label(f_crop, text="安全留白(像素)：").grid(row=1, column=4, sticky="e", padx=5, pady=3)
        ttk.Spinbox(f_crop, from_=0, to=20, textvariable=self.var_padding, width=6).grid(row=1, column=5, sticky="w")

        # 4. 按键自定义
        f_keys = ttk.LabelFrame(self.root, text="4. 常规模式按键自定义（SELECT 呼出跳转菜单 · START 开关放大锁定）")
        f_keys.pack(fill="x", **pad)

        key_names = list(NDS_KEYS.keys())
        self.key_vars = {
            "zoom_in": tk.StringVar(value="方向键 右 (RIGHT)"),
            "zoom_out": tk.StringVar(value="方向键 左 (LEFT)"),
            "next_page": tk.StringVar(value="方向键 上 (UP)"),
            "prev_page": tk.StringVar(value="方向键 下 (DOWN)"),
            "next_chap": tk.StringVar(value="L 肩键"),
            "prev_chap": tk.StringVar(value="R 肩键"),
        }
        key_labels = [
            ("放大画面：", "zoom_in", 0, 0),
            ("缩小画面：", "zoom_out", 0, 2),
            ("下一页：", "next_page", 1, 0),
            ("上一页：", "prev_page", 1, 2),
            ("下一话：", "next_chap", 2, 0),
            ("上一话：", "prev_chap", 2, 2),
        ]
        for text, k, r, c in key_labels:
            ttk.Label(f_keys, text=text).grid(row=r, column=c, sticky="e", padx=8, pady=3)
            ttk.Combobox(f_keys, textvariable=self.key_vars[k], values=key_names, state="readonly", width=18).grid(row=r, column=c + 1, sticky="w", padx=5, pady=3)

        ttk.Label(
            f_keys,
            text="提示：按 START 进入放大锁定模式（十字键平移 | L/R 下一页/上一页 | A/B 缩放 | X/Y 调移速）",
            foreground="#2b5b84",
        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=8, pady=(2, 4))

        # 5. 进度与按钮
        f_run = ttk.Frame(self.root)
        f_run.pack(fill="x", padx=10, pady=6)

        self.btn_start = ttk.Button(f_run, text="开始生成 .nds 文件", command=self.start_build)
        self.btn_start.pack(fill="x", ipady=5)

        self.progress = ttk.Progressbar(self.root, mode="determinate")
        self.progress.pack(fill="x", padx=10, pady=3)

        self.log_text = tk.Text(self.root, height=7, state="disabled", bg="#f7f7f7")
        self.log_text.pack(fill="both", expand=True, padx=10, pady=(3, 8))

    def _add_path_row(self, parent, row, label, var, cmd):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="e", padx=5, pady=3)
        ttk.Entry(parent, textvariable=var, width=54).grid(row=row, column=1, columnspan=2, sticky="w", padx=5)
        ttk.Button(parent, text="浏览...", command=cmd, width=8).grid(row=row, column=3, padx=5)

    def refresh_chapter_list(self):
        self.chap_listbox.delete(0, "end")
        total_p = 0
        type_tag = {"dir": "文件夹", "zip": "ZIP", "epub": "EPUB", "pdf": "PDF"}
        for idx, ch in enumerate(self.chapters, start=1):
            total_p += ch["pages"]
            self.chap_listbox.insert(
                "end",
                f"[{idx:04d}]  {ch['name']}   ({type_tag.get(ch['type'], '')}, {ch['pages']} 页)"
            )
        self.lbl_chap_summary.config(text=f"当前：{len(self.chapters)} 话，共 {total_p} 页")

    def add_folder(self):
        d = filedialog.askdirectory(title="选择漫画文件夹（支持多话目录、单层图片目录或 PDF/ZIP/EPUB 合集目录）")
        if not d:
            return
        try:
            found = scan_dir_chapters(d)
            if not found:
                messagebox.showwarning("未找到漫画", "该文件夹下未检测到图片、PDF、ZIP/CBZ 或 EPUB 文件。")
                return
            self.chapters.extend(found)
            self.refresh_chapter_list()
            if not self.var_icon.get().strip():
                for ext in ("png", "jpg", "jpeg", "webp", "bmp"):
                    p = os.path.join(d, f"icon.{ext}")
                    if os.path.isfile(p):
                        self.var_icon.set(p)
                        break
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def add_files(self):
        paths = filedialog.askopenfilenames(
            title="选择 PDF / ZIP / CBZ / EPUB 漫画文件（可多选）",
            filetypes=[
                ("漫画文件", "*.pdf *.zip *.cbz *.epub"),
                ("EPUB 电子书", "*.epub"),
                ("PDF 文件", "*.pdf"),
                ("压缩包", "*.zip *.cbz"),
            ]
        )
        if not paths:
            return
        added = 0
        try:
            for p in sorted(paths, key=natural_sort_key):
                ext = os.path.splitext(p)[1].lower()
                if ext == ".pdf":
                    ch = scan_pdf_chapter(p)
                elif ext == ".epub":
                    ch = scan_epub_chapter(p)
                else:
                    ch = scan_zip_chapter(p)
                if ch:
                    self.chapters.append(ch)
                    added += 1
            if added == 0:
                messagebox.showwarning("提示", "所选文件中未检测到有效漫画页面。")
            self.refresh_chapter_list()
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def move_chapter(self, delta: int):
        sel = self.chap_listbox.curselection()
        if not sel:
            return
        idx = sel[0]
        new_idx = idx + delta
        if 0 <= new_idx < len(self.chapters):
            self.chapters[idx], self.chapters[new_idx] = self.chapters[new_idx], self.chapters[idx]
            self.refresh_chapter_list()
            self.chap_listbox.selection_set(new_idx)

    def remove_chapter(self):
        sel = self.chap_listbox.curselection()
        if not sel:
            return
        del self.chapters[sel[0]]
        self.refresh_chapter_list()

    def clear_chapters(self):
        self.chapters.clear()
        self.refresh_chapter_list()

    def load_config(self):
        if not os.path.isfile(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if cfg.get("out_dir") and os.path.isdir(cfg["out_dir"]):
                self.var_out_dir.set(cfg["out_dir"])
            if cfg.get("device") in ("dsi", "ndsl"):
                self.var_device.set(cfg["device"])
            if "crop_enable" in cfg:
                self.var_crop_enable.set(bool(cfg["crop_enable"]))
            if "split_spread" in cfg:
                self.var_split_spread.set(bool(cfg["split_spread"]))
            if "threshold" in cfg:
                self.var_threshold.set(int(cfg["threshold"]))
            if "max_crop" in cfg:
                self.var_max_crop.set(int(cfg["max_crop"]))
            if "padding" in cfg:
                self.var_padding.set(int(cfg["padding"]))
            keys_cfg = cfg.get("keys", {})
            for k, var in self.key_vars.items():
                if keys_cfg.get(k) in NDS_KEYS:
                    var.set(keys_cfg[k])
        except Exception:
            pass

    def save_config(self):
        try:
            cfg = {
                "out_dir": self.var_out_dir.get().strip(),
                "device": self.var_device.get(),
                "crop_enable": self.var_crop_enable.get(),
                "split_spread": self.var_split_spread.get(),
                "threshold": self.var_threshold.get(),
                "max_crop": self.var_max_crop.get(),
                "padding": self.var_padding.get(),
                "keys": {k: v.get() for k, v in self.key_vars.items()},
            }
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def on_close(self):
        self.save_config()
        self.root.destroy()

    def _random_sample(self):
        pool = []
        for ch in self.chapters:
            for item in ch["items"]:
                pool.append((ch, item))
        return random.choice(pool) if pool else None

    def open_crop_preview(self):
        sample = self._random_sample()
        if not sample:
            messagebox.showwarning("提示", "请先导入漫画文件夹、PDF、ZIP/CBZ 或 EPUB！")
            return

        self.preview_sample = sample

        if self.preview_win and self.preview_win.winfo_exists():
            self.preview_win.lift()
            self._render_crop_preview()
            return

        win = tk.Toplevel(self.root)
        win.title("自动切白边效果预览")
        win.geometry("760x560")
        win.resizable(False, False)
        self.preview_win = win

        f_ctrl = ttk.Frame(win)
        f_ctrl.pack(fill="x", padx=10, pady=8)
        self.lbl_preview_file = ttk.Label(f_ctrl, text="", foreground="#444444")
        self.lbl_preview_file.pack(side="left")

        ttk.Button(f_ctrl, text="🔄 按当前参数刷新", command=self._render_crop_preview).pack(side="right", padx=4)
        ttk.Button(f_ctrl, text="🎲 随机换一页", command=self._pick_random_preview).pack(side="right", padx=4)

        f_imgs = ttk.Frame(win)
        f_imgs.pack(fill="both", expand=True, padx=10, pady=5)

        f_left = ttk.LabelFrame(f_imgs, text="裁切前（原图）")
        f_left.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self.lbl_before_info = ttk.Label(f_left, text="")
        self.lbl_before_info.pack(pady=2)
        self.lbl_before_img = ttk.Label(f_left, background="#222222", anchor="center")
        self.lbl_before_img.pack(fill="both", expand=True, padx=6, pady=6)

        f_right = ttk.LabelFrame(f_imgs, text="裁切后（实际效果）")
        f_right.pack(side="right", fill="both", expand=True, padx=(5, 0))
        self.lbl_after_info = ttk.Label(f_right, text="")
        self.lbl_after_info.pack(pady=2)
        self.lbl_after_img = ttk.Label(f_right, background="#222222", anchor="center")
        self.lbl_after_img.pack(fill="both", expand=True, padx=6, pady=6)

        self._render_crop_preview()

    def _pick_random_preview(self):
        sample = self._random_sample()
        if sample:
            self.preview_sample = sample
            self._render_crop_preview()

    def _render_crop_preview(self):
        if not self.preview_sample:
            return
        try:
            chap, item = self.preview_sample
            orig = load_chapter_page_image(chap, item)
            cropped = auto_crop_white_margins(
                orig,
                self.var_crop_enable.get(),
                self.var_threshold.get(),
                0.015,
                self.var_padding.get(),
                self.var_max_crop.get() / 100.0,
            )

            item_desc = f"第 {item + 1} 页" if chap["type"] == "pdf" else os.path.basename(str(item))
            self.lbl_preview_file.config(text=f"当前抽样：{chap['name']} / {item_desc}")
            self.lbl_before_info.config(text=f"尺寸：{orig.width} × {orig.height}")
            self.lbl_after_info.config(text=f"尺寸：{cropped.width} × {cropped.height}")

            disp_orig = orig.copy()
            disp_orig.thumbnail((340, 440), Image.Resampling.LANCZOS)
            disp_crop = cropped.copy()
            disp_crop.thumbnail((340, 440), Image.Resampling.LANCZOS)

            self.preview_tk_before = ImageTk.PhotoImage(disp_orig)
            self.preview_tk_after = ImageTk.PhotoImage(disp_crop)
            self.lbl_before_img.config(image=self.preview_tk_before)
            self.lbl_after_img.config(image=self.preview_tk_after)
        except Exception as e:
            messagebox.showerror("预览失败", str(e))

    def open_help(self):
        if self.help_win and self.help_win.winfo_exists():
            self.help_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("使用帮助与制作说明")
        win.geometry("680x580")
        win.resizable(True, True)
        self.help_win = win

        notebook = ttk.Notebook(win)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        for title, content in HELP_TABS:
            frame = ttk.Frame(notebook)
            notebook.add(frame, text=title)

            scroll = ttk.Scrollbar(frame)
            scroll.pack(side="right", fill="y")

            txt = tk.Text(
                frame,
                wrap="word",
                yscrollcommand=scroll.set,
                font=("Microsoft YaHei", 10),
                padx=14,
                pady=12,
                spacing1=2,
                spacing2=3,
                bg="#ffffff",
                relief="flat",
            )
            txt.insert("1.0", content)
            txt.config(state="disabled")
            txt.pack(side="left", fill="both", expand=True)
            scroll.config(command=txt.yview)

        ttk.Button(win, text="关闭说明", command=win.destroy).pack(pady=(0, 10))

    def pick_out_dir(self):
        d = filedialog.askdirectory(title="选择生成后的 .nds 保存目录")
        if d:
            self.var_out_dir.set(d)

    def pick_icon(self):
        p = filedialog.askopenfilename(
            title="选择封面图标图片",
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.webp *.bmp"), ("所有文件", "*.*")]
        )
        if p:
            self.var_icon.set(p)

    def log(self, msg):
        def _append():
            self.log_text.config(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")
        self.root.after(0, _append)

    def set_progress(self, val, maximum=None):
        def _upd():
            if maximum is not None:
                self.progress["maximum"] = maximum
            self.progress["value"] = val
        self.root.after(0, _upd)

    def start_build(self):
        if not self.chapters:
            messagebox.showerror("提示", "请先导入漫画文件夹、PDF、ZIP/CBZ 或 EPUB！")
            return
        if len(self.chapters) > 256:
            messagebox.showerror("提示", "单卷最多支持 256 个章节，请先精简章节列表。")
            return

        out_dir = self.var_out_dir.get().strip()
        if not out_dir or not os.path.isdir(out_dir):
            messagebox.showerror("提示", "请先选择有效的输出保存位置！")
            return

        selected_keys = [v.get() for v in self.key_vars.values()]
        if len(selected_keys) != len(set(selected_keys)):
            if not messagebox.askyesno("按键重复提醒", "检测到有两个功能设置了相同的按键，可能导致掌机操作冲突。\n确定仍要继续生成吗？"):
                return

        dev = self.var_device.get()
        tpl_name = "template_dsi.nds" if dev == "dsi" else "template_ndsl.nds"
        tpl_path = get_template_path(tpl_name)
        if not os.path.isfile(tpl_path):
            messagebox.showerror("缺少模板", f"未找到模板文件：{tpl_name}\n请确认 templates 文件夹中包含该文件。")
            return

        self.save_config()
        self.btn_start.config(state="disabled")
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

        chapters_snapshot = list(self.chapters)
        threading.Thread(
            target=self._worker,
            args=(chapters_snapshot, out_dir, dev, tpl_path),
            daemon=True,
        ).start()

    def _worker(self, chapters_snapshot, out_dir, dev, tpl_path):
        try:
            scale = 4 if dev == "dsi" else 3
            full_w, full_h = 256 * scale, 192 * scale
            total_pages = sum(ch["pages"] for ch in chapters_snapshot)

            self.set_progress(0, total_pages + 1)
            workers = min(8, max(2, os.cpu_count() or 4))
            self.log(f"共 {len(chapters_snapshot)} 个章节，原始总计 {total_pages} 页，启用 {workers} 线程并行转码...")

            enable_crop = self.var_crop_enable.get()
            split_spread = self.var_split_spread.get()
            threshold = self.var_threshold.get()
            max_ratio = self.var_max_crop.get() / 100.0
            padding = self.var_padding.get()

            done_lock = threading.Lock()
            io_lock = threading.Lock()
            done_count = [0]

            def process_one_item(chap, item):
                if chap["type"] in ("pdf", "zip", "epub"):
                    with io_lock:
                        img = load_chapter_page_image(chap, item)
                else:
                    img = load_chapter_page_image(chap, item)

                sub_imgs = []
                if split_spread and img.width > img.height * 1.15:
                    mid = img.width // 2
                    sub_imgs.append(img.crop((mid, 0, img.width, img.height)))
                    sub_imgs.append(img.crop((0, 0, mid, img.height)))
                else:
                    sub_imgs.append(img)

                out_pages = []
                for sub in sub_imgs:
                    sub = auto_crop_white_margins(sub, enable_crop, threshold, 0.015, padding, max_ratio)
                    sub = sub.transpose(Image.Transpose.ROTATE_270)
                    out_pages.append((
                        img_to_rgb555_bytes(sub, 256, 192),
                        img_to_rgb555_bytes(sub, 512, 384),
                        img_to_rgb555_bytes(sub, full_w, full_h),
                    ))

                with done_lock:
                    done_count[0] += 1
                    self.set_progress(done_count[0])
                return out_pages

            chapters_data = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                for chap_idx, chap in enumerate(chapters_snapshot, start=1):
                    chap_code = f"{chap_idx:04d}"
                    futures = [executor.submit(process_one_item, chap, it) for it in chap["items"]]
                    files = []
                    page_num = 1
                    for fut in futures:
                        for thumb_b, mid_b, full_b in fut.result():
                            files.append((f"page{page_num:03d}_thumb.bin", thumb_b))
                            files.append((f"page{page_num:03d}_mid.bin", mid_b))
                            files.append((f"page{page_num:03d}_full.bin", full_b))
                            page_num += 1
                    chapters_data.append((chap_code, files))
                    self.log(f"[转码完成] {chap_code} ← {chap['name']}（输出 {page_num - 1} 页）")

            k_vals = [
                NDS_KEYS[self.key_vars["zoom_in"].get()],
                NDS_KEYS[self.key_vars["zoom_out"].get()],
                NDS_KEYS[self.key_vars["next_page"].get()],
                NDS_KEYS[self.key_vars["prev_page"].get()],
                NDS_KEYS[self.key_vars["next_chap"].get()],
                NDS_KEYS[self.key_vars["prev_chap"].get()],
            ]
            keys_cfg = (" ".join(str(v) for v in k_vals) + "\n").encode("ascii")
            root_files = [("keys.cfg", keys_cfg)]

            rom_name = self.var_rom_name.get().strip() or f"comic-{dev}"
            if rom_name.lower().endswith(".nds"):
                rom_name = rom_name[:-4]
            for ch in r'\/:*?"<>|':
                rom_name = rom_name.replace(ch, "_")
            out_path = os.path.join(out_dir, f"{rom_name}.nds")

            nds_title = self.var_nds_title.get().strip() or rom_name
            icon_path = self.var_icon.get().strip()

            self.log("正在封装 .nds 文件并写入图标、标题与按键配置...")
            pack_nds_rom(tpl_path, out_path, root_files, chapters_data, icon_path, nds_title)
            self.set_progress(total_pages + 1)
            size_mb = os.path.getsize(out_path) / (1024 * 1024)
            self.log(f"✅ 全部完成！输出文件：{out_path}（{size_mb:.2f} MB）")
            self.root.after(0, lambda: messagebox.showinfo("制作成功", f"已成功生成：\n{out_path}\n大小：{size_mb:.2f} MB"))
        except Exception as e:
            self.log(f"❌ 出错：{e}")
            self.root.after(0, lambda: messagebox.showerror("制作失败", str(e)))
        finally:
            self.root.after(0, lambda: self.btn_start.config(state="normal"))


if __name__ == "__main__":
    root = tk.Tk()
    app = MangaMakerApp(root)
    root.mainloop()

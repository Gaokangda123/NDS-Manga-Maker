import concurrent.futures
import io
import json
import os
import posixpath
import random
import re
import struct
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
import zlib
import numpy as np
from PIL import Image, ImageOps, ImageTk

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

try:
    import fitz  # PyMuPDF
    HAS_FITZ = True
except ImportError:
    HAS_FITZ = False

BASE_IMG_EXTS = {
    ".jpg", ".jpeg", ".png", ".bmp", ".webp",
    ".tiff", ".tif", ".gif",
}
OPTIONAL_IMG_EXTS = {".avif", ".heic", ".heif"}


def _detect_supported_img_exts():
    exts = set(BASE_IMG_EXTS)
    try:
        reg = {k.lower() for k in Image.registered_extensions().keys()}
        exts.update(OPTIONAL_IMG_EXTS & reg)
    except Exception:
        pass
    return exts


IMG_EXTS = _detect_supported_img_exts()
UNSUPPORTED_OPTIONAL_EXTS = OPTIONAL_IMG_EXTS - IMG_EXTS

WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

# SELECT/START 固定保留，不参与映射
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

# 默认 1950 MB 避开部分老内核 2 GiB 有符号偏移边界；NDS 硬上限 4 GiB
VOL_LIMIT_PRESETS = {
    "512 MB": 512,
    "1 GB（1024 MB）": 1024,
    "2 GB（1950 MB，推荐）": 1950,
    "3.5 GB（仅新内核）": 3584,
}
DEFAULT_VOL_LIMIT_LABEL = "2 GB（1950 MB，推荐）"

ZOOM_OPTIONS_DSI = ["1.5x", "2.0x", "2.5x", "3.0x", "4.0x"]
ZOOM_OPTIONS_NDSL = ["1.5x", "2.0x", "2.5x", "3.0x"]

HELP_TABS = [
    (
        "导入与分卷",
        """• 导入文件夹：递归扫描图片目录、PDF、EPUB、ZIP/CBZ。
• 导入文件：可多选混选 PDF、EPUB、ZIP/CBZ 或散图。
• 列表保留原名，打包时自动编号；未清空继续导入会合并成合集。
• 超过单卷上限会自动拆分为 -Part01.nds、-Part02.nds。
  （NDS 硬上限 4 GiB；默认 1950 MB 避开部分老内核 2 GiB 边界）"""
    ),
    (
        "画质与图标",
        """• 选图裁切 / 取首图：拖动红框取 1:1 区域，实时显示 15 色效果。
• 自动切白边：按亮度+色差判白，保护彩漫浅色；老扫描件可勾“忽略外圈1%黑缝”。
• 去底灰：适合灰底黑白扫描漫，彩漫建议关闭。
• DSi 版需 16MB 内存，不能在 NDSL 上运行。"""
    ),
    (
        "掌机操作",
        """（将掌机逆时针旋转 90° 竖握）
• 常规：右屏按住放大，左屏预览下一页，按键切换倍率与翻页。
• 锁定（START 开关）：十字键平移 | L/R 下一页/上一页 | A/B 缩放 | X/Y 移速。
• 跳转（SELECT）：上下 ±1 页 | 左右 ±10 页 | L/R 换话 | A 确认 | B 取消。
• 进度保存在同目录 .pos 文件，删除即可重置；合盖自动休眠。"""
    ),
]


def enable_windows_dpi_awareness():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_dpi_scale(widget) -> float:
    try:
        return max(1.0, min(2.5, widget.winfo_fpixels("1i") / 96.0))
    except Exception:
        return 1.0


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


def _natural_segment_key(seg: str):
    parts = re.split(r"(\d+)", seg)
    typed = tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts if p)
    return (typed, seg.lower())


def natural_sort_key(text: str):
    norm = str(text).replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    segs = [s for s in norm.split("/") if s]
    if not segs:
        return (((), ""),)
    return tuple(_natural_segment_key(s) for s in segs)


def is_img_name(name: str) -> bool:
    base = os.path.basename(name)
    if base.startswith(".") or base.startswith("__"):
        return False
    ext = os.path.splitext(base)[1].lower()
    return ext in IMG_EXTS


def chapter_unique_key(ch: dict):
    norm_path = os.path.normcase(os.path.abspath(ch["path"]))
    if ch["type"] == "dir":
        items_sig = tuple(os.path.normcase(os.path.abspath(p)) for p in ch["items"])
        return ("dir", norm_path, items_sig)
    return (ch["type"], norm_path)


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
        "name": os.path.basename(zip_path),
        "type": "zip",
        "path": zip_path,
        "items": members,
        "pages": len(members),
    }


def _norm_zip_member(path: str) -> str:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return posixpath.normpath(p).lstrip("/")


def _resolve_zip_ref(base_dir: str, raw_href: str, name_map: dict, name_map_lower: dict):
    if not raw_href:
        return None
    href = raw_href.strip().split("#", 1)[0].split("?", 1)[0]
    if not href or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", href):
        return None

    candidates = []
    unquoted = urllib.parse.unquote(href)
    for variant in (unquoted, href):
        if variant.startswith("/"):
            cand = posixpath.normpath(variant.lstrip("/"))
        elif base_dir:
            cand = posixpath.normpath(posixpath.join(base_dir, variant))
        else:
            cand = posixpath.normpath(variant)
        cand = cand.lstrip("/")
        if cand not in candidates:
            candidates.append(cand)

    for cand in candidates:
        if cand in name_map:
            return name_map[cand]
        low = cand.lower()
        if low in name_map_lower:
            return name_map_lower[low]
    return None


_HTML_IMG_REF_RE = re.compile(
    r"""<(?:[a-zA-Z0-9_-]+:)?(?:img|image)\b[^>]*?\b(?:src|(?:[a-zA-Z0-9_-]+:)?href)\s*=\s*(?:"([^"]+)"|'([^']+)')""",
    re.IGNORECASE | re.DOTALL,
)


def _extract_images_from_xhtml(raw_bytes: bytes, xhtml_member: str, name_map: dict, name_map_lower: dict):
    base_dir = posixpath.dirname(_norm_zip_member(xhtml_member))
    refs = []
    try:
        root = ET.fromstring(raw_bytes)
        for elem in root.iter():
            tag_local = elem.tag.split("}")[-1].lower()
            if tag_local == "img":
                src = elem.attrib.get("src", "")
                if src:
                    refs.append(src)
            elif tag_local == "image":
                for k, v in elem.attrib.items():
                    if k.split("}")[-1].lower() == "href" and v:
                        refs.append(v)
                        break
    except Exception:
        text = raw_bytes.decode("utf-8", errors="ignore")
        for m in _HTML_IMG_REF_RE.finditer(text):
            ref = m.group(1) or m.group(2)
            if ref:
                refs.append(ref)

    resolved = []
    for ref in refs:
        member = _resolve_zip_ref(base_dir, ref, name_map, name_map_lower)
        if member and is_img_name(member):
            resolved.append(member)
    return resolved


def scan_epub_chapter(epub_path: str):
    ordered_members = []
    fallback_members = []

    with zipfile.ZipFile(epub_path, "r") as zf:
        raw_names = [
            m for m in zf.namelist()
            if not m.endswith("/") and "__MACOSX" not in m
        ]
        name_map = {}
        name_map_lower = {}
        for m in raw_names:
            norm = _norm_zip_member(m)
            name_map.setdefault(norm, m)
            name_map_lower.setdefault(norm.lower(), m)

        fallback_members = sorted(
            (m for m in raw_names if is_img_name(m)),
            key=natural_sort_key,
        )

        try:
            container_member = _resolve_zip_ref("", "META-INF/container.xml", name_map, name_map_lower)
            if container_member:
                container_xml = ET.fromstring(zf.read(container_member))
                rootfile = container_xml.find(".//{*}rootfile")
                opf_href = rootfile.attrib.get("full-path", "") if rootfile is not None else ""
                opf_member = _resolve_zip_ref("", opf_href, name_map, name_map_lower)
                if opf_member:
                    opf_dir = posixpath.dirname(_norm_zip_member(opf_member))
                    opf_xml = ET.fromstring(zf.read(opf_member))

                    manifest = {}
                    for item in opf_xml.findall(".//{*}manifest/{*}item"):
                        item_id = item.attrib.get("id", "")
                        href = item.attrib.get("href", "")
                        media_type = item.attrib.get("media-type", "").lower()
                        if item_id and href:
                            resolved_member = _resolve_zip_ref(opf_dir, href, name_map, name_map_lower)
                            manifest[item_id] = (resolved_member, media_type)

                    seen = set()
                    for itemref in opf_xml.findall(".//{*}spine/{*}itemref"):
                        idref = itemref.attrib.get("idref", "")
                        if idref not in manifest:
                            continue
                        member, media_type = manifest[idref]
                        if not member:
                            continue
                        ext = os.path.splitext(member)[1].lower()
                        if (media_type.startswith("image/") or is_img_name(member)) and member not in seen:
                            if is_img_name(member):
                                ordered_members.append(member)
                                seen.add(member)
                        elif media_type in ("application/xhtml+xml", "text/html") or ext in (".xhtml", ".html", ".htm"):
                            try:
                                page_bytes = zf.read(member)
                                for img_member in _extract_images_from_xhtml(page_bytes, member, name_map, name_map_lower):
                                    if img_member not in seen:
                                        ordered_members.append(img_member)
                                        seen.add(img_member)
                            except Exception:
                                continue

                    if not ordered_members:
                        for member, media_type in manifest.values():
                            if member and (media_type.startswith("image/") or is_img_name(member)) and is_img_name(member) and member not in seen:
                                ordered_members.append(member)
                                seen.add(member)
                        ordered_members.sort(key=natural_sort_key)
        except Exception:
            ordered_members = []

    members = ordered_members or fallback_members
    if not members:
        return None
    return {
        "name": os.path.basename(epub_path),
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
        "name": os.path.basename(pdf_path),
        "type": "pdf",
        "path": pdf_path,
        "items": list(range(n)),
        "pages": n,
    }


def scan_mixed_files(paths: list):
    chapters = []
    img_groups = {}
    img_dir_order = []

    for p in sorted(paths, key=natural_sort_key):
        ext = os.path.splitext(p)[1].lower()
        if ext == ".pdf":
            ch = scan_pdf_chapter(p)
            if ch:
                chapters.append(ch)
        elif ext == ".epub":
            ch = scan_epub_chapter(p)
            if ch:
                chapters.append(ch)
        elif ext in (".zip", ".cbz"):
            ch = scan_zip_chapter(p)
            if ch:
                chapters.append(ch)
        elif ext in IMG_EXTS:
            parent = os.path.dirname(os.path.abspath(p))
            if parent not in img_groups:
                img_groups[parent] = []
                img_dir_order.append(parent)
            img_groups[parent].append(p)
        elif ext in UNSUPPORTED_OPTIONAL_EXTS:
            raise RuntimeError(
                f"当前运行环境未安装 {ext.upper()} 解码插件（无法读取 {os.path.basename(p)}）。\n"
                f"可安装 pillow-heif，或先转换为 JPG/PNG/WebP。"
            )

    for parent in img_dir_order:
        imgs = sorted(img_groups[parent], key=natural_sort_key)
        if not imgs:
            continue
        if len(imgs) == 1:
            chap_name = os.path.basename(imgs[0])
        else:
            chap_name = os.path.basename(parent.rstrip("\\/")) or os.path.basename(imgs[0])
        chapters.append({
            "name": chap_name,
            "type": "dir",
            "path": parent,
            "items": imgs,
            "pages": len(imgs),
        })

    return chapters


def scan_dir_chapters(folder: str):
    chapters = []
    folder_abs = os.path.abspath(folder)

    for root_dir, dirs, files in os.walk(folder_abs):
        dirs[:] = sorted(
            (d for d in dirs if not d.startswith(".") and d != "__MACOSX"),
            key=natural_sort_key,
        )
        files_sorted = sorted(files, key=natural_sort_key)
        is_top = (os.path.normcase(root_dir) == os.path.normcase(folder_abs))

        imgs = [
            os.path.join(root_dir, f) for f in files_sorted
            if is_img_name(f) and not (is_top and os.path.splitext(f)[0].lower() == "icon")
        ]
        if imgs:
            chap_name = (
                os.path.basename(folder_abs.rstrip("\\/")) or folder_abs
                if is_top
                else os.path.relpath(root_dir, folder_abs).replace("\\", "/")
            )
            chapters.append({
                "name": chap_name,
                "type": "dir",
                "path": root_dir,
                "items": imgs,
                "pages": len(imgs),
            })

        for f in files_sorted:
            full = os.path.join(root_dir, f)
            ext = os.path.splitext(f)[1].lower()
            if ext in (".zip", ".cbz"):
                ch = scan_zip_chapter(full)
            elif ext == ".epub":
                ch = scan_epub_chapter(full)
            elif ext == ".pdf":
                ch = scan_pdf_chapter(full)
            else:
                ch = None
            if ch:
                chapters.append(ch)

    chapters.sort(key=lambda c: natural_sort_key(c["path"] if c["type"] != "dir" else os.path.join(c["path"], "")))
    return chapters


def _to_rgb_with_white_bg(im: Image.Image) -> Image.Image:
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        white_bg = Image.new("RGB", rgba.size, (255, 255, 255))
        white_bg.paste(rgba, mask=rgba.getchannel("A"))
        return white_bg
    if im.mode != "RGB":
        return im.convert("RGB")
    return im.copy()


def load_chapter_page_image(chap: dict, item, zip_cache: dict = None, pdf_cache: dict = None, pdf_lock=None) -> Image.Image:
    ctype = chap["type"]
    if ctype == "dir":
        with Image.open(item) as im:
            return _to_rgb_with_white_bg(im)
    elif ctype in ("zip", "epub"):
        zpath = chap["path"]
        if zip_cache is not None:
            zf = zip_cache.get(zpath)
            if zf is None:
                zf = zipfile.ZipFile(zpath, "r")
                zip_cache[zpath] = zf
            data = zf.read(item)
        else:
            with zipfile.ZipFile(zpath, "r") as zf:
                data = zf.read(item)
        with Image.open(io.BytesIO(data)) as im:
            return _to_rgb_with_white_bg(im)
    elif ctype == "pdf":  # PyMuPDF 不支持多线程并发，需锁串行
        if not HAS_FITZ:
            raise RuntimeError("未安装 PyMuPDF 库，无法读取 PDF！\n请在命令行运行：pip install pymupdf")
        ppath = chap["path"]

        def _render_pdf():
            if pdf_cache is not None:
                doc = pdf_cache.get(ppath)
                if doc is None:
                    doc = fitz.open(ppath)
                    pdf_cache[ppath] = doc
                page = doc[item]
                rect = page.rect
                long_edge = max(rect.width, rect.height, 1.0)
                zoom = max(1.5, min(3.0, 1600.0 / long_edge))
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            else:
                with fitz.open(ppath) as doc:
                    page = doc[item]
                    rect = page.rect
                    long_edge = max(rect.width, rect.height, 1.0)
                    zoom = max(1.5, min(3.0, 1600.0 / long_edge))
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

        if pdf_lock is not None:
            with pdf_lock:
                return _render_pdf()
        return _render_pdf()
    raise ValueError(f"未知图源类型：{ctype}")


def crc16_nds(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc >> 1) ^ 0xA001) if (crc & 1) else (crc >> 1)
    return crc


def get_auto_crop_box(img, enable, threshold, content_ratio, padding, max_ratio, max_chroma=18, ignore_edge_noise=False):
    w, h = img.size
    if not enable or w < 8 or h < 8:
        return (0, 0, w, h)

    rgb_img = img if img.mode == "RGB" else img.convert("RGB")
    arr = np.asarray(rgb_img, dtype=np.uint8)
    c_min = arr.min(axis=2)
    c_max = arr.max(axis=2)
    chroma = c_max.astype(np.int16) - c_min.astype(np.int16)

    is_margin = (c_min >= threshold) & (chroma <= max_chroma)
    has_content = ~is_margin

    if ignore_edge_noise:
        sx = max(2, int(w * 0.01))
        sy = max(2, int(h * 0.01))
        ex = w - sx
        ey = h - sy
        if ex <= sx or ey <= sy:
            sx, sy, ex, ey = 0, 0, w, h
    else:
        sx, sy, ex, ey = 0, 0, w, h

    inner = has_content[sy:ey, sx:ex]
    ih, iw = inner.shape
    min_row_px = max(2, int(round(iw * content_ratio)))
    min_col_px = max(2, int(round(ih * content_ratio)))

    row_active = inner.sum(axis=1) >= min_row_px
    col_active = inner.sum(axis=0) >= min_col_px

    active_rows = np.flatnonzero(row_active)
    active_cols = np.flatnonzero(col_active)
    if active_rows.size == 0 or active_cols.size == 0:
        return (0, 0, w, h)

    y_min = int(active_rows[0]) + sy
    y_max = int(active_rows[-1]) + sy
    x_min = int(active_cols[0]) + sx
    x_max = int(active_cols[-1]) + sx

    top = 0 if y_min <= sy and not ignore_edge_noise else max(0, y_min - padding)
    bottom = h if y_max >= ey - 1 and not ignore_edge_noise else min(h, y_max + 1 + padding)
    left = 0 if x_min <= sx and not ignore_edge_noise else max(0, x_min - padding)
    right = w if x_max >= ex - 1 and not ignore_edge_noise else min(w, x_max + 1 + padding)

    if ignore_edge_noise:
        if active_rows[0] == 0:
            top = 0
        if active_rows[-1] == ih - 1:
            bottom = h
        if active_cols[0] == 0:
            left = 0
        if active_cols[-1] == iw - 1:
            right = w

    max_x = int(w * max_ratio)
    max_y = int(h * max_ratio)
    left = min(left, max_x)
    right = max(right, w - max_x)
    top = min(top, max_y)
    bottom = max(bottom, h - max_y)

    if right <= left or bottom <= top:
        return (0, 0, w, h)
    return (int(left), int(top), int(right), int(bottom))


def auto_crop_white_margins(img, enable, threshold, content_ratio, padding, max_ratio, max_chroma=18, ignore_edge_noise=False):
    box = get_auto_crop_box(img, enable, threshold, content_ratio, padding, max_ratio, max_chroma, ignore_edge_noise)
    if box == (0, 0, img.width, img.height):
        return img
    return img.crop(box)


def build_crop_compare_images(orig_img: Image.Image, proc_img: Image.Image, crop_box: tuple, box_w: int, box_h: int, show_overlay: bool = True):
    ow, oh = orig_img.size
    pw, ph = proc_img.size
    cl, ct, cr, cb = crop_box
    is_cropped = (cl > 0 or ct > 0 or cr < ow or cb < oh)

    s_orig = min(box_w / max(1, ow), box_h / max(1, oh))
    s_proc = min(box_w / max(1, pw), box_h / max(1, ph))

    dw_o = max(1, int(round(ow * s_o))) if (s_o := s_orig) else 1
    dh_o = max(1, int(round(oh * s_orig)))
    dw_p = max(1, int(round(pw * s_proc)))
    dh_p = max(1, int(round(ph * s_proc)))

    disp_orig = orig_img.resize((dw_o, dh_o), Image.Resampling.LANCZOS)
    disp_proc = proc_img.resize((dw_p, dh_p), Image.Resampling.LANCZOS)

    disp_crop_rect = None
    if is_cropped:
        cx0 = max(0, int(round(cl * dw_o / ow)))
        cy0 = max(0, int(round(ct * dh_o / oh)))
        cx1 = min(dw_o, max(cx0 + 1, int(round(cr * dw_o / ow))))
        cy1 = min(dh_o, max(cy0 + 1, int(round(cb * dh_o / oh))))
        disp_crop_rect = (cx0, cy0, cx1, cy1)
        if show_overlay:
            arr = np.asarray(disp_orig, dtype=np.float32).copy()
            mask = np.ones((dh_o, dw_o), dtype=bool)
            mask[cy0:cy1, cx0:cx1] = False
            arr[mask] = arr[mask] * 0.70 + np.array([255.0, 68.0, 68.0], dtype=np.float32) * 0.30
            disp_orig = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")

    gain = (s_proc / s_orig) if s_orig > 0 else 1.0
    area_removed = (1.0 - (pw * ph) / max(1.0, ow * oh)) * 100.0
    return {
        "disp_orig": disp_orig,
        "disp_proc": disp_proc,
        "crop_rect": disp_crop_rect,
        "is_cropped": is_cropped,
        "gain": gain,
        "area_removed": max(0.0, area_removed),
    }


def enhance_manga_contrast(img: Image.Image, enable: bool, black_point: int, white_point: int) -> Image.Image:
    if not enable:
        return img
    bp = max(0, min(120, int(black_point)))
    wp = max(bp + 30, min(255, int(white_point)))
    arr = np.asarray(img, dtype=np.float32)
    arr = (arr - bp) * (255.0 / (wp - bp))
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def fit_img_to_canvas(img: Image.Image, w: int, h: int) -> Image.Image:
    ow, oh = img.size
    ratio = min(w / ow, h / oh)
    nw, nh = max(1, int(ow * ratio)), max(1, int(oh * ratio))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(resized, ((w - nw) // 2, (h - nh) // 2))
    return canvas


def quantize_pil_to_rgb555(img: Image.Image) -> Image.Image:
    arr = np.asarray(img, dtype=np.uint16)
    q5 = (arr * 31) // 255
    q8 = ((q5 << 3) | (q5 >> 2)).astype(np.uint8)
    return Image.fromarray(q8, mode="RGB")


def img_to_rgb555_bytes(img, w, h) -> bytes:
    canvas = fit_img_to_canvas(img, w, h)
    arr = np.array(canvas, dtype=np.uint32)
    r = arr[:, :, 0] * 31 // 255
    g = arr[:, :, 1] * 31 // 255
    b = arr[:, :, 2] * 31 // 255
    rgb555 = r | (g << 5) | (b << 10) | (1 << 15)
    return rgb555.astype("<u2").tobytes()


def build_nds_sim_buffers(upright_img: Image.Image, full_scale: int) -> dict:
    rot = upright_img.transpose(Image.Transpose.ROTATE_270)
    full_w, full_h = 256 * full_scale, 192 * full_scale
    return {
        "thumb": quantize_pil_to_rgb555(fit_img_to_canvas(rot, 256, 192)),
        "mid": quantize_pil_to_rgb555(fit_img_to_canvas(rot, 512, 384)),
        "full": quantize_pil_to_rgb555(fit_img_to_canvas(rot, full_w, full_h)),
        "full_scale": full_scale,
    }


def clamp_nds_center(tx: int, ty: int, multiplier: float):
# 与 main.cpp clamp_center_to_zoom 保持一致
    rw = int(256.0 / multiplier)
    rh = (rw * 3) // 4
    half_w = rw // 2
    half_h = rh // 2
    tx = max(half_w, min(256 - half_w, int(tx)))
    ty = max(half_h, min(192 - half_h, int(ty)))
    return tx, ty


def simulate_nds_zoom_crop(buffers: dict, multiplier: float, tx: int, ty: int):
# 与 main.cpp update_hd_crop_scaled 一致
    use_mid = multiplier <= 2.01
    src_img = buffers["mid"] if use_mid else buffers["full"]
    src_scale = 2 if use_mid else buffers["full_scale"]
    src_w, src_h = src_img.size

    crop_w = int(src_w / multiplier)
    crop_h = (crop_w * 3) // 4

    hd_cx = tx * src_scale
    hd_cy = ty * src_scale

    start_x = max(0, min(src_w - crop_w, hd_cx - (crop_w // 2)))
    start_y = max(0, min(src_h - crop_h, hd_cy - (crop_h // 2)))

    patch = src_img.crop((start_x, start_y, start_x + crop_w, start_y + crop_h))
    if crop_w == 256 and crop_h == 192:
        zoomed_nds = patch
        mode_desc = "1:1 点对点直出"
    else:
        zoomed_nds = quantize_pil_to_rgb555(patch.resize((256, 192), Image.Resampling.BILINEAR))
        mode_desc = "双线性缩放"

    upright_zoom = zoomed_nds.transpose(Image.Transpose.ROTATE_90)
    src_tag = f"mid ({src_w}×{src_h})" if use_mid else f"full ({src_w}×{src_h})"
    return upright_zoom, src_tag, mode_desc


def get_upright_radar_rect(tx: int, ty: int, multiplier: float):
    rw = int(256.0 / multiplier)
    rh = (rw * 3) // 4
    rx = max(0, min(256 - rw, tx - (rw // 2)))
    ry = max(0, min(192 - rh, ty - (rh // 2)))

    px0 = ry
    px1 = ry + rh
    py0 = 256 - (rx + rw)
    py1 = 256 - rx
    return px0, py0, px1, py1


def quantize_nds_icon_image(img: Image.Image):
    img = img.convert("RGB")
    w, h = img.size
    if w != h:
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        img = img.crop((left, top, left + side, top + side))
    img = img.resize((32, 32), Image.Resampling.LANCZOS)
    return img.quantize(colors=15, method=Image.Quantize.MEDIANCUT)


def build_nds_icon(img_source):
    if isinstance(img_source, Image.Image):
        img = img_source
    else:
        with Image.open(img_source) as im:
            img = im.convert("RGB")

    q = quantize_nds_icon_image(img)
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


def truncate_utf16le(text: str, max_bytes: int = 254) -> bytes:
    # 避免截断 UTF-16-LE 代理对
    out = bytearray()
    for ch in text:
        enc = ch.encode("utf-16-le")
        if len(out) + len(enc) > max_bytes:
            break
        out.extend(enc)
    return bytes(out)


def sanitize_filename(name: str, fallback: str = "comic") -> str:
    cleaned = name.strip()
    if cleaned.lower().endswith(".nds"):
        cleaned = cleaned[:-4]
    for ch in r'\/:*?"<>|':
        cleaned = cleaned.replace(ch, "_")
    cleaned = cleaned.strip().rstrip(" .")
    if not cleaned or cleaned.upper() in WIN_RESERVED_NAMES:
        return fallback
    return cleaned


def patch_banner(rom: bytearray, icon_source, nds_title: str):
    banner_off = struct.unpack_from("<I", rom, 0x68)[0]
    if banner_off == 0:
        return
    ver = struct.unpack_from("<H", rom, banner_off)[0]
    banner_len = {0x0001: 0x840, 0x0002: 0x940, 0x0003: 0xA40, 0x0103: 0x23C0}.get(ver, 0x840)
    banner = bytearray(rom[banner_off:banner_off + banner_len])

    if isinstance(icon_source, Image.Image) or (icon_source and os.path.isfile(icon_source)):
        tiles, pal = build_nds_icon(icon_source)
        banner[0x020:0x220] = tiles
        banner[0x220:0x240] = pal

    title_text = nds_title.replace("/", "\n")
    encoded = truncate_utf16le(title_text, 254)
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


def pack_nds_rom_streaming(
    template_path: str,
    out_path: str,
    root_files: list,
    chapters_meta: list,
    payload_path: str,
    icon_source,
    nds_title: str,
):
    # 流式写入临时载荷再原子替换，降低大卷内存峰值
    with open(template_path, "rb") as f:
        header_buf = bytearray(f.read())

    header_buf.extend(b"\x00" * (align_up(len(header_buf), 0x200) - len(header_buf)))

    fnt_offset = len(header_buf)
    total_dirs = 1 + len(chapters_meta)

    main_table = bytearray()
    sub_tables = bytearray()
    main_table_size = total_dirs * 8

    root_sub_off = main_table_size + len(sub_tables)
    main_table.extend(struct.pack("<IHH", root_sub_off, 0, total_dirs))

    for fname, _ in root_files:
        nb = fname.encode("ascii")
        sub_tables.append(len(nb))
        sub_tables.extend(nb)
    for idx, (chap_name, _) in enumerate(chapters_meta, start=1):
        nb = chap_name.encode("ascii")
        sub_tables.append(0x80 | len(nb))
        sub_tables.extend(nb)
        sub_tables.extend(struct.pack("<H", 0xF000 + idx))
    sub_tables.append(0x00)

    file_id_cursor = len(root_files)
    total_file_count = len(root_files)

    for chap_name, files_meta in chapters_meta:
        sub_off = main_table_size + len(sub_tables)
        main_table.extend(struct.pack("<IHH", sub_off, file_id_cursor, 0xF000))
        for fname, _, _ in files_meta:
            nb = fname.encode("ascii")
            sub_tables.append(len(nb))
            sub_tables.extend(nb)
            file_id_cursor += 1
            total_file_count += 1
        sub_tables.append(0x00)

    fnt_bytes = bytes(main_table + sub_tables)
    fnt_size = len(fnt_bytes)
    fnt_pad = b"\x00" * (align_up(fnt_offset + fnt_size, 0x200) - (fnt_offset + fnt_size))

    fat_offset = fnt_offset + fnt_size + len(fnt_pad)
    fat_size = total_file_count * 8
    data_start = align_up(fat_offset + fat_size, 0x200)
    fat_tail_pad = b"\x00" * (data_start - (fat_offset + fat_size))

    fat_bytes = bytearray()
    root_blob = bytearray()
    cur_pos = data_start
    for _, data in root_files:
        start = cur_pos
        end = start + len(data)
        if end > 0xFFFFFFFF:
            raise ValueError("单卷体积超过 NDS ROM 4GB 硬上限！")
        fat_bytes.extend(struct.pack("<II", start, end))
        root_blob.extend(data)
        pad_n = align_up(len(data), 4) - len(data)
        if pad_n:
            root_blob.extend(b"\x00" * pad_n)
        cur_pos = end + pad_n

    chap_data_base = cur_pos
    payload_size = os.path.getsize(payload_path) if payload_path and os.path.isfile(payload_path) else 0
    for _, files_meta in chapters_meta:
        for _, rel_start, raw_len in files_meta:
            abs_start = chap_data_base + rel_start
            abs_end = abs_start + raw_len
            if abs_end > 0xFFFFFFFF:
                raise ValueError("单卷体积超过 NDS ROM 4GB (4294967295 字节) 硬上限，请开启【自动分卷打包】或降低单卷上限！")
            fat_bytes.extend(struct.pack("<II", abs_start, abs_end))

    total_rom_size = chap_data_base + payload_size
    if total_rom_size > 0xFFFFFFFF:
        raise ValueError("单卷体积超过 NDS ROM 4GB (4294967295 字节) 硬上限，请开启【自动分卷打包】或降低单卷上限！")

    cap = 0
    while (131072 << cap) < total_rom_size and cap < 20:
        cap += 1

    header_buf[0x14] = cap
    struct.pack_into("<I", header_buf, 0x40, fnt_offset)
    struct.pack_into("<I", header_buf, 0x44, fnt_size)
    struct.pack_into("<I", header_buf, 0x48, fat_offset)
    struct.pack_into("<I", header_buf, 0x4C, fat_size)
    struct.pack_into("<I", header_buf, 0x80, total_rom_size)

    patch_banner(header_buf, icon_source, nds_title)
    struct.pack_into("<H", header_buf, 0x15E, crc16_nds(bytes(header_buf[0x000:0x15E])))

    tmp_out = out_path + ".tmp"
    try:
        with open(tmp_out, "wb") as out_f:
            out_f.write(header_buf)
            out_f.write(fnt_bytes)
            out_f.write(fnt_pad)
            out_f.write(fat_bytes)
            out_f.write(fat_tail_pad)
            if root_blob:
                out_f.write(root_blob)
            if payload_size > 0:
                with open(payload_path, "rb") as in_f:
                    while True:
                        chunk = in_f.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        out_f.write(chunk)
        os.replace(tmp_out, out_path)
    except Exception:
        try:
            if os.path.exists(tmp_out):
                os.remove(tmp_out)
        except OSError:
            pass
        raise


class IconCropDialog(tk.Toplevel):
    def __init__(self, parent, img: Image.Image, on_confirm):
        super().__init__(parent)
        self.title("裁切图标")
        self.dpi = get_dpi_scale(parent)
        win_w = int(round(650 * self.dpi))
        win_h = int(round(490 * self.dpi))
        scr_w = self.winfo_screenwidth()
        scr_h = self.winfo_screenheight()
        win_w = min(win_w, int(scr_w * 0.90))
        win_h = min(win_h, int(scr_h * 0.88))
        pos_x = max(0, (scr_w - win_w) // 2)
        pos_y = max(0, (scr_h - win_h) // 2)
        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.orig_img = img.convert("RGB")
        self.on_confirm = on_confirm
        self.canvas_size = int(round(360 * min(self.dpi, 1.6)))
        self.preview_mul = 6 if self.dpi >= 1.5 else 4

        ow, oh = self.orig_img.size
        self.scale = min(self.canvas_size / ow, self.canvas_size / oh)
        self.disp_w = max(1, int(round(ow * self.scale)))
        self.disp_h = max(1, int(round(oh * self.scale)))
        self.off_x = (self.canvas_size - self.disp_w) // 2
        self.off_y = (self.canvas_size - self.disp_h) // 2

        self.disp_img = self.orig_img.resize((self.disp_w, self.disp_h), Image.Resampling.LANCZOS)
        self.tk_disp = ImageTk.PhotoImage(self.disp_img)

        self.max_box = min(self.disp_w, self.disp_h)
        self.min_box = min(24, self.max_box)
        self.box_size = self.max_box
        self.box_x = (self.disp_w - self.box_size) // 2
        self.box_y = (self.disp_h - self.box_size) // 2
        self.drag_start = None
        self.tk_prev_big = None
        self.tk_prev_small = None

        self._build_ui()
        self._redraw_box()

    def _build_ui(self):
        main_f = ttk.Frame(self, padding=10)
        main_f.pack(fill="both", expand=True)

        left_f = ttk.Frame(main_f)
        left_f.pack(side="left", fill="both")

        self.canvas = tk.Canvas(
            left_f,
            width=self.canvas_size,
            height=self.canvas_size,
            bg="#222222",
            highlightthickness=1,
            highlightbackground="#666666",
            cursor="fleur",
        )
        self.canvas.pack()
        self.canvas.create_image(self.off_x, self.off_y, anchor="nw", image=self.tk_disp)
        self.rect_outer = self.canvas.create_rectangle(0, 0, 0, 0, outline="#000000", width=3)
        self.rect_id = self.canvas.create_rectangle(0, 0, 0, 0, outline="#ff3b30", width=2)

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._step_size(10))
        self.canvas.bind("<Button-5>", lambda e: self._step_size(-10))

        ctrl_f = ttk.Frame(left_f)
        ctrl_f.pack(fill="x", pady=(8, 0))
        ttk.Label(ctrl_f, text="选区：").pack(side="left")
        self.var_size = tk.IntVar(value=self.box_size)
        self.slider = ttk.Scale(
            ctrl_f,
            from_=self.min_box,
            to=self.max_box,
            variable=self.var_size,
            command=self._on_slider,
        )
        self.slider.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(ctrl_f, text="重置", width=6, command=self._reset_box).pack(side="right")

        ttk.Label(
            left_f,
            text="拖动移动，滚轮或滑块缩放",
            foreground="#666666",
        ).pack(anchor="w", pady=(5, 0))

        right_f = ttk.Frame(main_f)
        right_f.pack(side="right", fill="both", expand=True, padx=(14, 0))

        ttk.Label(right_f, text=f"15色预览 ({self.preview_mul}×)", font=("Microsoft YaHei", 9, "bold")).pack(pady=(6, 4))
        self.lbl_prev_big = ttk.Label(right_f, background="#111111")
        self.lbl_prev_big.pack(pady=4)

        ttk.Label(right_f, text="实际 32×32").pack(pady=(12, 4))
        self.lbl_prev_small = ttk.Label(right_f, background="#111111")
        self.lbl_prev_small.pack(pady=4)

        self.lbl_crop_dim = ttk.Label(right_f, text="", foreground="#555555")
        self.lbl_crop_dim.pack(pady=(8, 0))

        btn_f = ttk.Frame(right_f)
        btn_f.pack(side="bottom", fill="x", pady=(16, 4))
        ttk.Button(btn_f, text="确定", command=self._confirm).pack(fill="x", ipady=4, pady=(0, 6))
        ttk.Button(btn_f, text="取消", command=self.destroy).pack(fill="x")

    def _clamp_box(self):
        self.box_size = max(self.min_box, min(self.max_box, int(self.box_size)))
        self.box_x = max(0, min(self.disp_w - self.box_size, int(self.box_x)))
        self.box_y = max(0, min(self.disp_h - self.box_size, int(self.box_y)))

    def _reset_box(self):
        self.box_size = self.max_box
        self.box_x = (self.disp_w - self.box_size) // 2
        self.box_y = (self.disp_h - self.box_size) // 2
        self.var_size.set(self.box_size)
        self._redraw_box()

    def _on_press(self, event):
        ix = event.x - self.off_x
        iy = event.y - self.off_y
        inside = (self.box_x <= ix <= self.box_x + self.box_size) and (self.box_y <= iy <= self.box_y + self.box_size)
        if not inside:
            self.box_x = int(ix - self.box_size / 2)
            self.box_y = int(iy - self.box_size / 2)
            self._clamp_box()
            self._redraw_box()
        self.drag_start = (event.x, event.y, self.box_x, self.box_y)

    def _on_drag(self, event):
        if not self.drag_start:
            return
        sx, sy, bx, by = self.drag_start
        self.box_x = bx + (event.x - sx)
        self.box_y = by + (event.y - sy)
        self._clamp_box()
        self._redraw_box()

    def _on_slider(self, val):
        cx = self.box_x + self.box_size / 2
        cy = self.box_y + self.box_size / 2
        self.box_size = int(float(val))
        self.box_x = int(cx - self.box_size / 2)
        self.box_y = int(cy - self.box_size / 2)
        self._clamp_box()
        self._redraw_box()

    def _step_size(self, delta: int):
        new_size = max(self.min_box, min(self.max_box, self.box_size + delta))
        self.var_size.set(new_size)
        self._on_slider(new_size)

    def _on_wheel(self, event):
        self._step_size(10 if event.delta > 0 else -10)

    def _get_cropped_orig(self) -> Image.Image:
        x0 = int(round(self.box_x / self.scale))
        y0 = int(round(self.box_y / self.scale))
        x1 = int(round((self.box_x + self.box_size) / self.scale))
        y1 = int(round((self.box_y + self.box_size) / self.scale))
        ow, oh = self.orig_img.size
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(ow, max(x0 + 1, x1)), min(oh, max(y0 + 1, y1))
        return self.orig_img.crop((x0, y0, x1, y1))

    def _redraw_box(self):
        x0 = self.off_x + self.box_x
        y0 = self.off_y + self.box_y
        x1 = x0 + self.box_size
        y1 = y0 + self.box_size
        self.canvas.coords(self.rect_outer, x0, y0, x1, y1)
        self.canvas.coords(self.rect_id, x0, y0, x1, y1)

        disp_crop = self.disp_img.crop((
            self.box_x,
            self.box_y,
            min(self.disp_w, self.box_x + self.box_size),
            min(self.disp_h, self.box_y + self.box_size),
        ))
        q_img = quantize_nds_icon_image(disp_crop).convert("RGB")
        big_sz = 32 * self.preview_mul
        big_img = q_img.resize((big_sz, big_sz), Image.Resampling.NEAREST)

        self.tk_prev_big = ImageTk.PhotoImage(big_img)
        self.tk_prev_small = ImageTk.PhotoImage(q_img)
        self.lbl_prev_big.config(image=self.tk_prev_big)
        self.lbl_prev_small.config(image=self.tk_prev_small)

        orig_side = int(round(self.box_size / self.scale))
        self.lbl_crop_dim.config(text=f"选区：{orig_side}×{orig_side} px")

    def _confirm(self):
        self.on_confirm(self._get_cropped_orig())
        self.destroy()


class QualityZoomPreviewDialog(tk.Toplevel):
    DISP_SCALES = {  # 仅整数倍 NEAREST 放大，避免双线性涂抹
        "1× (192×256)": 1,
        "2× (384×512)": 2,
        "3× (576×768)": 3,
    }

    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.dpi = get_dpi_scale(app.root)
        self.title("画质与缩放预览")

        scr_w = self.winfo_screenwidth()
        scr_h = self.winfo_screenheight()

        if scr_h >= 1120 and scr_w >= 1320:
            default_disp = "3× (576×768)"
        elif scr_h >= 740 and scr_w >= 880:
            default_disp = "2× (384×512)"
        else:
            default_disp = "1× (192×256)"

        self.pool = []
        self.pool_idx = 0

        self.cur_orig = None
        self.cur_cropped_only = None
        self.cur_crop_box = (0, 0, 0, 0)
        self.cur_enhanced = None
        self.cur_enh_params = None
        self.cur_full_scale = 4
        self.sim_buffers_map = {}
        self._cmp_resize_job = None
        self._last_cmp_size = (0, 0)

        self.sim_tx = 255
        self.sim_ty = 191

        self.var_zoom = tk.StringVar(value=app.var_default_zoom.get())
        self.var_disp_scale = tk.StringVar(value=default_disp)
        self.var_show_raw = tk.BooleanVar(value=False)
        self.var_show_crop_overlay = tk.BooleanVar(value=True)
        self.var_spread_side = tk.StringVar(value="右半页")
        self.cur_is_spread = False

        self.tk_before = None
        self.tk_after = None
        self.tk_sim_zoom = None
        self.tk_sim_touch = None

        self._apply_window_geometry(self.DISP_SCALES[default_disp], center=True)
        self._build_ui()
        self.refresh_pool_and_pick(random_pick=True)

    def _apply_window_geometry(self, disp_scale: int, center: bool = False):
        scr_w = self.winfo_screenwidth()
        scr_h = self.winfo_screenheight()
        canvas_w = 192 * disp_scale
        canvas_h = 256 * disp_scale

        req_w = max(int(round(820 * self.dpi)), canvas_w * 2 + int(round(110 * self.dpi)))
        req_h = max(int(round(580 * self.dpi)), canvas_h + int(round(235 * self.dpi)))

        win_w = min(req_w, int(scr_w * 0.94))
        win_h = min(req_h, int(scr_h * 0.90))

        if center:
            pos_x = max(0, (scr_w - win_w) // 2)
            pos_y = max(0, (scr_h - win_h) // 2 - int(15 * self.dpi))
            self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
            min_w = min(int(round(740 * self.dpi)), int(scr_w * 0.92))
            min_h = min(int(round(520 * self.dpi)), int(scr_h * 0.85))
            self.minsize(min_w, min_h)
        else:
            cur_w = self.winfo_width()
            cur_h = self.winfo_height()
            if cur_w < win_w or cur_h < win_h:
                new_w = max(cur_w, win_w)
                new_h = max(cur_h, win_h)
                self.geometry(f"{new_w}x{new_h}")

    def _build_ui(self):
        f_top = ttk.Frame(self, padding=(10, 8, 10, 3))
        f_top.pack(fill="x")

        self.lbl_sample = ttk.Label(f_top, text="", foreground="#333333")
        self.lbl_sample.pack(side="left")

        ttk.Button(f_top, text="刷新", command=self.reload_current_sample).pack(side="right", padx=(4, 0))
        ttk.Button(f_top, text="随机", command=self.pick_random).pack(side="right", padx=4)
        ttk.Button(f_top, text="下一页 ▶", width=8, command=lambda: self.step_page(1)).pack(side="right", padx=2)
        ttk.Button(f_top, text="◀ 上一页", width=8, command=lambda: self.step_page(-1)).pack(side="right", padx=2)

        f_quick = ttk.Frame(self, padding=(10, 2, 10, 4))
        f_quick.pack(fill="x")

        ttk.Checkbutton(
            f_quick,
            text="去底灰",
            variable=self.app.var_enhance_enable,
            command=self._on_enhance_toggled,
        ).pack(side="left")

        ttk.Label(f_quick, text="白场:").pack(side="left", padx=(8, 0))
        sp_wp = ttk.Spinbox(
            f_quick,
            from_=200,
            to=250,
            textvariable=self.app.var_white_point,
            width=4,
            command=self._on_enhance_params_changed,
        )
        sp_wp.pack(side="left", padx=(2, 6))
        sp_wp.bind("<Return>", lambda e: self._on_enhance_params_changed())
        sp_wp.bind("<FocusOut>", lambda e: self._on_enhance_params_changed())

        ttk.Label(f_quick, text="暗部:").pack(side="left")
        sp_bp = ttk.Spinbox(
            f_quick,
            from_=0,
            to=80,
            textvariable=self.app.var_black_point,
            width=4,
            command=self._on_enhance_params_changed,
        )
        sp_bp.pack(side="left", padx=(2, 14))
        sp_bp.bind("<Return>", lambda e: self._on_enhance_params_changed())
        sp_bp.bind("<FocusOut>", lambda e: self._on_enhance_params_changed())

        ttk.Checkbutton(
            f_quick,
            text="看原图",
            variable=self.var_show_raw,
            command=self._on_show_raw_toggled,
        ).pack(side="left")

        self.cb_spread_side = ttk.Combobox(
            f_quick,
            textvariable=self.var_spread_side,
            values=["右半页", "左半页"],
            state="disabled",
            width=7,
        )
        self.cb_spread_side.pack(side="right", padx=(4, 0))
        self.cb_spread_side.bind("<<ComboboxSelected>>", lambda e: self.reload_current_sample(reset_pos=True))
        ttk.Label(f_quick, text="跨页:").pack(side="right")

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(2, 8))
        self.nb.bind("<<NotebookTabChanged>>", self._on_preview_tab_changed)

        tab_sim = ttk.Frame(self.nb, padding=6)
        tab_cmp = ttk.Frame(self.nb, padding=6)
        self.nb.add(tab_sim, text="  缩放预览  ")
        self.nb.add(tab_cmp, text="  裁切对比  ")

        self._build_tab_sim(tab_sim)
        self._build_tab_compare(tab_cmp)

    def _build_tab_sim(self, parent):
        f_ctrl = ttk.Frame(parent)
        f_ctrl.pack(fill="x", pady=(0, 6))

        ttk.Label(f_ctrl, text="倍率：").pack(side="left")
        self.cb_zoom = ttk.Combobox(
            f_ctrl,
            textvariable=self.var_zoom,
            values=ZOOM_OPTIONS_DSI,
            state="readonly",
            width=7,
        )
        self.cb_zoom.pack(side="left", padx=(2, 12))
        self.cb_zoom.bind("<<ComboboxSelected>>", lambda e: self._render_sim_views())

        ttk.Label(f_ctrl, text="窗口：").pack(side="left")
        cb_disp = ttk.Combobox(
            f_ctrl,
            textvariable=self.var_disp_scale,
            values=list(self.DISP_SCALES.keys()),
            state="readonly",
            width=22,
        )
        cb_disp.pack(side="left", padx=(2, 12))
        cb_disp.bind("<<ComboboxSelected>>", lambda e: self._on_disp_scale_changed())

        f_screens = ttk.Frame(parent)
        f_screens.pack(fill="both", expand=True)

        f_left_wrap = ttk.LabelFrame(f_screens, text="上屏")
        f_left_wrap.pack(side="left", fill="both", expand=True, padx=(0, 5))
        self.lbl_sim_zoom_info = ttk.Label(f_left_wrap, text="", foreground="#2b5b84")
        self.lbl_sim_zoom_info.pack(pady=(2, 2))
        self.canvas_zoom = tk.Canvas(f_left_wrap, bg="#181818", highlightthickness=1, highlightbackground="#555555")
        self.canvas_zoom.pack(expand=True, pady=(0, 4))
        self.zoom_img_id = self.canvas_zoom.create_image(0, 0, anchor="nw")

        f_right_wrap = ttk.LabelFrame(f_screens, text="下屏（拖动定位，滚轮缩放）")
        f_right_wrap.pack(side="right", fill="both", expand=True, padx=(5, 0))
        self.canvas_touch = tk.Canvas(
            f_right_wrap,
            bg="#181818",
            highlightthickness=1,
            highlightbackground="#555555",
            cursor="crosshair",
        )
        self.canvas_touch.pack(expand=True, pady=(0, 4))
        self.touch_img_id = self.canvas_touch.create_image(0, 0, anchor="nw")
        self.radar_outer_id = self.canvas_touch.create_rectangle(0, 0, 0, 0, outline="#000000", width=3)
        self.radar_inner_id = self.canvas_touch.create_rectangle(0, 0, 0, 0, outline="#ff3b30", width=2)

        self.canvas_touch.bind("<ButtonPress-1>", self._on_touch_move)
        self.canvas_touch.bind("<B1-Motion>", self._on_touch_move)
        for c in (self.canvas_touch, self.canvas_zoom):
            c.bind("<MouseWheel>", self._on_zoom_wheel)
            c.bind("<Button-4>", lambda e: self._step_zoom(1))
            c.bind("<Button-5>", lambda e: self._step_zoom(-1))

        self._apply_canvas_sizes()

    def _get_ui_bg(self) -> str:
        try:
            bg = ttk.Style(self).lookup("TFrame", "background")
            if bg:
                self.winfo_rgb(bg)
                return bg
        except Exception:
            pass
        try:
            bg = self.cget("bg")
            if bg:
                self.winfo_rgb(bg)
                return bg
        except Exception:
            pass
        return "#f0f0f0"

    def _build_tab_compare(self, parent):
        f_bar = ttk.Frame(parent)
        f_bar.pack(fill="x", pady=(0, 4))
        ttk.Checkbutton(
            f_bar,
            text="标注裁切框",
            variable=self.var_show_crop_overlay,
            command=self._render_compare_tab,
        ).pack(side="left")

        f_imgs = ttk.Frame(parent)
        f_imgs.pack(fill="both", expand=True)
        f_imgs.columnconfigure(0, weight=1, uniform="cmp")
        f_imgs.columnconfigure(1, weight=1, uniform="cmp")
        f_imgs.rowconfigure(0, weight=1)

        ui_bg = self._get_ui_bg()

        f_left = ttk.LabelFrame(f_imgs, text="原图")
        f_left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        self.lbl_before_info = ttk.Label(f_left, text="")
        self.lbl_before_info.pack(pady=(3, 2))
        self.canvas_before = tk.Canvas(f_left, bg=ui_bg, highlightthickness=0, bd=0)
        self.canvas_before.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        f_right = ttk.LabelFrame(f_imgs, text="处理后")
        f_right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.lbl_after_info = ttk.Label(f_right, text="", foreground="#2e7d32")
        self.lbl_after_info.pack(pady=(3, 2))
        self.canvas_after = tk.Canvas(f_right, bg=ui_bg, highlightthickness=0, bd=0)
        self.canvas_after.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        self.canvas_before.bind("<Configure>", self._on_compare_canvas_resize)

    def _on_preview_tab_changed(self, event=None):
        try:
            if self.nb.index("current") == 1:
                self._last_cmp_size = (0, 0)
                self.after_idle(self._render_compare_tab)
        except Exception:
            pass

    def _on_compare_canvas_resize(self, event):
        if event.width < 40 or event.height < 40:
            return
        if (event.width, event.height) == self._last_cmp_size:
            return
        if self._cmp_resize_job is not None:
            self.after_cancel(self._cmp_resize_job)
        self._cmp_resize_job = self.after(60, self._render_compare_tab)

    def _get_disp_scale(self) -> int:
        return int(self.DISP_SCALES.get(self.var_disp_scale.get(), 2))

    def _apply_canvas_sizes(self):
        s = self._get_disp_scale()
        w, h = 192 * s, 256 * s
        self.canvas_zoom.config(width=w, height=h)
        self.canvas_touch.config(width=w, height=h)

    def _on_disp_scale_changed(self):
        s = self._get_disp_scale()
        self._apply_canvas_sizes()
        self._apply_window_geometry(s, center=False)
        self._render_sim_views()

    def _get_zoom_options(self):
        return ZOOM_OPTIONS_DSI if self.app.var_device.get() == "dsi" else ZOOM_OPTIONS_NDSL

    def _get_multiplier(self) -> float:
        try:
            return float(self.var_zoom.get().replace("x", ""))
        except Exception:
            return 3.0

    def _step_zoom(self, delta: int):
        opts = self._get_zoom_options()
        cur = self.var_zoom.get()
        idx = opts.index(cur) if cur in opts else len(opts) - 1
        new_idx = max(0, min(len(opts) - 1, idx + delta))
        if new_idx != idx:
            self.var_zoom.set(opts[new_idx])
            self._render_sim_views()

    def _on_zoom_wheel(self, event):
        self._step_zoom(1 if event.delta > 0 else -1)

    def _on_touch_move(self, event):
        s = self._get_disp_scale()
        px = max(0, min(191, int(event.x // s)))
        py = max(0, min(255, int(event.y // s)))
        self.sim_tx = 255 - py
        self.sim_ty = px
        self._render_sim_views()

    def _safe_int(self, var, default: int, lo: int, hi: int) -> int:
        try:
            v = int(var.get())
        except Exception:
            return default
        return max(lo, min(hi, v))

    def _read_enhance_params(self):
        bp = self._safe_int(self.app.var_black_point, 25, 0, 80)
        wp = self._safe_int(self.app.var_white_point, 230, 200, 250)
        if wp < bp + 30:
            wp = min(255, bp + 30)
        return bp, wp

    def _ensure_sim_buffer(self, key: str):
        if key == "enhanced":
            self._ensure_enhanced_ready()
            return
        if key in self.sim_buffers_map:
            return
        if key == "cropped_only" and self.cur_cropped_only is not None:
            self.sim_buffers_map["cropped_only"] = build_nds_sim_buffers(self.cur_cropped_only, self.cur_full_scale)
        elif key == "orig" and self.cur_orig is not None:
            self.sim_buffers_map["orig"] = build_nds_sim_buffers(self.cur_orig, self.cur_full_scale)

    def _ensure_enhanced_ready(self):
        if self.cur_cropped_only is None:
            return
        params = self._read_enhance_params()
        if self.cur_enh_params != params or self.cur_enhanced is None:
            self.cur_enhanced = enhance_manga_contrast(self.cur_cropped_only, True, params[0], params[1])
            self.cur_enh_params = params
            self.sim_buffers_map.pop("enhanced", None)
        if "enhanced" not in self.sim_buffers_map:
            self.sim_buffers_map["enhanced"] = build_nds_sim_buffers(self.cur_enhanced, self.cur_full_scale)

    def _on_show_raw_toggled(self):
        if self.cur_orig is None:
            return
        self._render_sim_views()

    def _on_enhance_toggled(self):
        if self.cur_orig is None:
            return
        if self.var_show_raw.get():
            self.var_show_raw.set(False)
        if self.app.var_enhance_enable.get():
            self._ensure_enhanced_ready()
        self._render_compare_tab()
        self._render_sim_views()

    def _on_enhance_params_changed(self):
        if self.cur_orig is None:
            return
        self.cur_enh_params = None
        if self.app.var_enhance_enable.get():
            self._ensure_enhanced_ready()
            self._render_compare_tab()
            self._render_sim_views()

    def on_main_params_changed(self):
        if self.pool:
            self.reload_current_sample(reset_pos=False)

    def refresh_pool_and_pick(self, random_pick: bool = False):
        self.pool = [
            (ch, item)
            for ch in self.app.chapters
            for item in ch["items"]
        ]
        if not self.pool:
            self.cur_orig = None
            self.cur_cropped_only = None
            self.cur_enhanced = None
            self.sim_buffers_map.clear()
            self.lbl_sample.config(text="列表为空，请先导入漫画")
            return
        if random_pick:
            self.pool_idx = random.randrange(len(self.pool))
        else:
            self.pool_idx = min(self.pool_idx, len(self.pool) - 1)
        self.reload_current_sample(reset_pos=random_pick)

    def pick_random(self):
        self.refresh_pool_and_pick(random_pick=True)

    def step_page(self, delta: int):
        if not self.pool:
            self.refresh_pool_and_pick(random_pick=True)
            return
        self.pool_idx = (self.pool_idx + delta) % len(self.pool)
        self.reload_current_sample(reset_pos=True)

    def reload_current_sample(self, reset_pos: bool = False):
        if not self.pool:
            return
        try:
            chap, item = self.pool[self.pool_idx]
            raw_img = load_chapter_page_image(chap, item)

            split_note = ""
            orig = raw_img
            is_spread = bool(self.app.var_split_spread.get() and raw_img.width > raw_img.height * 1.15)
            self.cur_is_spread = is_spread
            if is_spread:
                self.cb_spread_side.config(state="readonly")
                mid = raw_img.width // 2
                if self.var_spread_side.get() == "左半页":
                    orig = raw_img.crop((0, 0, mid, raw_img.height))
                    split_note = "（跨页·左半页）"
                else:
                    orig = raw_img.crop((mid, 0, raw_img.width, raw_img.height))
                    split_note = "（跨页·右半页）"
            else:
                self.cb_spread_side.config(state="disabled")

            threshold = self._safe_int(self.app.var_threshold, 235, 180, 250)
            padding = self._safe_int(self.app.var_padding, 4, 0, 30)
            max_crop = self._safe_int(self.app.var_max_crop, 20, 5, 35)
            max_chroma = self._safe_int(self.app.var_max_chroma, 18, 0, 60)
            ignore_edge = bool(self.app.var_ignore_edge_noise.get())

            crop_box = get_auto_crop_box(
                orig,
                self.app.var_crop_enable.get(),
                threshold,
                0.003,
                padding,
                max_crop / 100.0,
                max_chroma=max_chroma,
                ignore_edge_noise=ignore_edge,
            )
            cropped_only = orig if crop_box == (0, 0, orig.width, orig.height) else orig.crop(crop_box)

            dev = self.app.var_device.get()
            full_scale = 4 if dev == "dsi" else 3
            opts = self._get_zoom_options()
            self.cb_zoom["values"] = opts
            if self.var_zoom.get() not in opts:
                self.var_zoom.set(opts[-1])

            self.cur_orig = orig
            self.cur_cropped_only = cropped_only
            self.cur_crop_box = crop_box
            self.cur_full_scale = full_scale
            self.cur_enhanced = None
            self.cur_enh_params = None
            self.sim_buffers_map = {}

            if reset_pos:
                self.sim_tx = 255
                self.sim_ty = 191

            dev_tag = "DSi (1024×768)" if dev == "dsi" else "NDSL (768×576)"
            item_desc = f"第 {item + 1} 页" if chap["type"] == "pdf" else os.path.basename(str(item))
            self.lbl_sample.config(
                text=f"{chap['name']} / {item_desc}{split_note} · {dev_tag}"
            )

            self._render_compare_tab()
            self._render_sim_views()
        except Exception as e:
            messagebox.showerror("预览失败", str(e), parent=self)

    def _render_compare_tab(self):
        self._cmp_resize_job = None
        if self.cur_orig is None or self.cur_cropped_only is None:
            return
        enh_on = self.app.var_enhance_enable.get()
        if enh_on:
            self._ensure_enhanced_ready()
            processed = self.cur_enhanced
            enh_tag = "去底灰：开"
        else:
            processed = self.cur_cropped_only
            enh_tag = "去底灰：关"

        self.update_idletasks()
        cw = self.canvas_before.winfo_width()
        ch = self.canvas_before.winfo_height()
        if cw < 60 or ch < 60:
            cur_w = max(self.winfo_width(), int(820 * self.dpi))
            cur_h = max(self.winfo_height(), int(600 * self.dpi))
            cw = max(320, (cur_w - int(72 * self.dpi)) // 2)
            ch = max(420, cur_h - int(200 * self.dpi))
        else:
            self._last_cmp_size = (cw, ch)

        pad = max(4, int(round(6 * self.dpi)))
        box_w = max(40, cw - pad * 2)
        box_h = max(40, ch - pad * 2)

        cmp_data = build_crop_compare_images(
            self.cur_orig,
            processed,
            self.cur_crop_box,
            box_w,
            box_h,
            show_overlay=self.var_show_crop_overlay.get(),
        )
        disp_orig = cmp_data["disp_orig"]
        disp_proc = cmp_data["disp_proc"]
        is_cropped = cmp_data["is_cropped"]
        gain = cmp_data["gain"]
        area_removed = cmp_data["area_removed"]

        self.lbl_before_info.config(
            text=f"原图：{self.cur_orig.width}×{self.cur_orig.height}"
                 + (f"（裁去 {area_removed:.1f}%）" if is_cropped else "")
        )
        if is_cropped and gain > 1.005:
            pct = (gain - 1.0) * 100.0
            self.lbl_after_info.config(
                text=f"裁切后：{processed.width}×{processed.height} · 放大 {gain:.2f}× (+{pct:.1f}%) · {enh_tag}",
                foreground="#2e7d32",
            )
        else:
            self.lbl_after_info.config(
                text=f"{processed.width}×{processed.height} · {enh_tag}",
                foreground="#444444",
            )

        self.tk_before = ImageTk.PhotoImage(disp_orig)
        self.tk_after = ImageTk.PhotoImage(disp_proc)

        self.canvas_before.delete("all")
        ox = (cw - disp_orig.width) // 2
        oy = (ch - disp_orig.height) // 2
        self.canvas_before.create_image(ox, oy, anchor="nw", image=self.tk_before)
        self.canvas_before.create_rectangle(
            ox - 1, oy - 1, ox + disp_orig.width, oy + disp_orig.height,
            outline="#999999", width=1,
        )
        if cmp_data["crop_rect"] is not None and self.var_show_crop_overlay.get():
            cx0, cy0, cx1, cy1 = cmp_data["crop_rect"]
            self.canvas_before.create_rectangle(
                ox + cx0, oy + cy0, ox + cx1 - 1, oy + cy1 - 1,
                outline="#e53935", width=2, dash=(6, 4),
            )

        self.canvas_after.delete("all")
        ax = (cw - disp_proc.width) // 2
        ay = (ch - disp_proc.height) // 2
        self.canvas_after.create_image(ax, ay, anchor="nw", image=self.tk_after)
        self.canvas_after.create_rectangle(
            ax - 1, ay - 1, ax + disp_proc.width, ay + disp_proc.height,
            outline="#2e7d32" if is_cropped else "#999999",
            width=2 if is_cropped else 1,
        )

    def _render_sim_views(self):
        if self.cur_orig is None:
            return

        if self.var_show_raw.get():
            buf_key = "orig"
            state_tag = "原始未处理"
        elif self.app.var_enhance_enable.get():
            buf_key = "enhanced"
            state_tag = "去底灰：开"
        else:
            buf_key = "cropped_only"
            state_tag = "去底灰：关"

        self._ensure_sim_buffer(buf_key)
        buffers = self.sim_buffers_map.get(buf_key)
        if not buffers:
            return

        mult = self._get_multiplier()
        self.sim_tx, self.sim_ty = clamp_nds_center(self.sim_tx, self.sim_ty, mult)

        upright_zoom, src_tag, mode_desc = simulate_nds_zoom_crop(buffers, mult, self.sim_tx, self.sim_ty)
        upright_touch = buffers["thumb"].transpose(Image.Transpose.ROTATE_90)

        s = self._get_disp_scale()
        dw, dh = 192 * s, 256 * s
        disp_zoom = upright_zoom if s == 1 else upright_zoom.resize((dw, dh), Image.Resampling.NEAREST)
        disp_touch = upright_touch if s == 1 else upright_touch.resize((dw, dh), Image.Resampling.NEAREST)

        self.tk_sim_zoom = ImageTk.PhotoImage(disp_zoom)
        self.tk_sim_touch = ImageTk.PhotoImage(disp_touch)
        self.canvas_zoom.itemconfig(self.zoom_img_id, image=self.tk_sim_zoom)
        self.canvas_touch.itemconfig(self.touch_img_id, image=self.tk_sim_touch)

        px0, py0, px1, py1 = get_upright_radar_rect(self.sim_tx, self.sim_ty, mult)
        r_coords = (px0 * s, py0 * s, px1 * s, py1 * s)
        self.canvas_touch.coords(self.radar_outer_id, *r_coords)
        self.canvas_touch.coords(self.radar_inner_id, *r_coords)

        self.lbl_sim_zoom_info.config(
            text=f"{mult:.1f}x · {state_tag} · {src_tag} · {mode_desc}"
        )


class MangaMakerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("NDS 漫画制作工具 v1.3.0")

        self.app_dir = get_app_dir()
        self.config_path = os.path.join(self.app_dir, "config.json")
        self.chapters = []
        self.cropped_icon_img = None
        self.cropped_icon_label = None
        self.help_win = None
        self.preview_win = None
        self._building = False
        self._closing = False

        self._init_geometry()
        self.build_ui()
        self.load_config()
        self._on_device_changed()
        self.refresh_chapter_list()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _init_geometry(self):
        self.dpi_scale = get_dpi_scale(self.root)
        scr_w = self.root.winfo_screenwidth()
        scr_h = self.root.winfo_screenheight()
        target_w = int(round(780 * self.dpi_scale))
        target_h = int(round(650 * self.dpi_scale))
        min_w = min(int(round(720 * self.dpi_scale)), int(scr_w * 0.92))
        min_h = min(int(round(560 * self.dpi_scale)), int(scr_h * 0.85))
        win_w = min(target_w, int(scr_w * 0.92))
        win_h = min(target_h, int(scr_h * 0.88))
        pos_x = max(0, (scr_w - win_w) // 2)
        pos_y = max(0, (scr_h - win_h) // 2 - int(18 * self.dpi_scale))
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(min_w, min_h)

    def build_ui(self):
        f_top = ttk.Frame(self.root)
        f_top.pack(side="top", fill="x", padx=10, pady=(6, 2))
        ttk.Button(f_top, text="帮助", command=self.open_help).pack(side="right")

        f_bottom = ttk.Frame(self.root)
        f_bottom.pack(side="bottom", fill="x", padx=10, pady=(2, 8))

        ttk.Separator(f_bottom, orient="horizontal").pack(fill="x", pady=(2, 6))

        self.btn_start = ttk.Button(f_bottom, text="开始生成 .nds", command=self.start_build)
        self.btn_start.pack(fill="x", ipady=5)

        self.progress = ttk.Progressbar(f_bottom, mode="determinate")
        self.progress.pack(fill="x", pady=(5, 4))

        f_log_wrap = ttk.Frame(f_bottom)
        f_log_wrap.pack(fill="x")
        log_scroll = ttk.Scrollbar(f_log_wrap)
        log_scroll.pack(side="right", fill="y")
        self.log_text = tk.Text(
            f_log_wrap,
            height=7,
            state="disabled",
            bg="#f7f7f7",
            yscrollcommand=log_scroll.set,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        log_scroll.config(command=self.log_text.yview)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(side="top", fill="both", expand=True, padx=10, pady=4)

        tab_main = ttk.Frame(self.notebook, padding=6)
        tab_quality = ttk.Frame(self.notebook, padding=8)
        tab_keys = ttk.Frame(self.notebook, padding=8)

        self.notebook.add(tab_main, text="  1. 图源与输出  ")
        self.notebook.add(tab_quality, text="  2. 画质与裁切  ")
        self.notebook.add(tab_keys, text="  3. 自定义按键  ")

        self._build_tab_main(tab_main)
        self._build_tab_quality(tab_quality)
        self._build_tab_keys(tab_keys)

    def _build_tab_main(self, parent):
        f_src = ttk.LabelFrame(parent, text="章节列表")
        f_src.pack(fill="both", expand=True, pady=(0, 6))

        f_src_btn = ttk.Frame(f_src)
        f_src_btn.pack(fill="x", padx=8, pady=(4, 2))

        self.btn_import = ttk.Button(f_src_btn, text="📥 导入漫画 ▾", command=self._show_import_menu)
        self.btn_import.pack(side="left", padx=(0, 8))

        self.import_menu = tk.Menu(self.root, tearoff=0)
        self.import_menu.add_command(
            label="📂 导入文件夹（自动识别子目录 / 散图 / PDF / EPUB / ZIP）",
            command=self.add_folder,
        )
        self.import_menu.add_command(
            label="📄 导入文件（可多选 PDF / EPUB / ZIP / CBZ / 漫画图片）",
            command=self.add_files,
        )

        self.lbl_chap_summary = ttk.Label(f_src_btn, text="0 话 0 页 · 上限 1950 MB", foreground="#333333")
        self.lbl_chap_summary.pack(side="right")

        f_list_wrap = ttk.Frame(f_src)
        f_list_wrap.pack(fill="both", expand=True, padx=8, pady=(2, 6))

        style = ttk.Style()
        style.configure("Chapter.Treeview", rowheight=max(20, int(round(22 * self.dpi_scale))))

        scroll = ttk.Scrollbar(f_list_wrap)
        scroll.pack(side="right", fill="y")

        self.chap_tree = ttk.Treeview(
            f_list_wrap,
            columns=("name", "pages"),
            show="headings",
            height=5,
            selectmode="extended",
            style="Chapter.Treeview",
            yscrollcommand=scroll.set,
        )
        self.chap_tree.heading("name", text="名称", anchor="w")
        self.chap_tree.heading("pages", text="页数", anchor="e")
        self.chap_tree.column("name", anchor="w", width=int(round(460 * self.dpi_scale)), stretch=True)
        self.chap_tree.column("pages", anchor="e", width=int(round(80 * self.dpi_scale)), stretch=False)
        self.chap_tree.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.chap_tree.yview)

        f_order = ttk.Frame(f_list_wrap)
        f_order.pack(side="right", fill="y", padx=(6, 0))
        ttk.Button(f_order, text="上移", width=6, command=lambda: self.move_chapter(-1)).pack(pady=1)
        ttk.Button(f_order, text="下移", width=6, command=lambda: self.move_chapter(1)).pack(pady=1)
        ttk.Button(f_order, text="移除", width=6, command=self.remove_chapter).pack(pady=1)
        ttk.Button(f_order, text="清空", width=6, command=self.clear_chapters).pack(pady=1)

        f_basic = ttk.LabelFrame(parent, text="输出设置")
        f_basic.pack(fill="x")
        f_basic.columnconfigure(1, weight=1)
        f_basic.columnconfigure(3, weight=1)

        self.var_out_dir = tk.StringVar(value=self.app_dir)
        self.var_icon = tk.StringVar()
        self.var_rom_name = tk.StringVar(value="MyComic-Vol01")
        self.var_nds_title = tk.StringVar(value="我的漫画/Vol.01")
        self.var_device = tk.StringVar(value="dsi")
        self.var_vol_limit = tk.StringVar(value=DEFAULT_VOL_LIMIT_LABEL)
        self.var_auto_split = tk.BooleanVar(value=True)

        ttk.Label(f_basic, text="输出位置：").grid(row=0, column=0, sticky="e", padx=5, pady=3)
        ttk.Entry(f_basic, textvariable=self.var_out_dir).grid(row=0, column=1, columnspan=3, sticky="we", padx=5)
        ttk.Button(f_basic, text="浏览...", command=self.pick_out_dir, width=9).grid(row=0, column=4, padx=5)

        ttk.Label(f_basic, text="封面图标：").grid(row=1, column=0, sticky="e", padx=5, pady=3)
        ttk.Entry(f_basic, textvariable=self.var_icon).grid(row=1, column=1, columnspan=2, sticky="we", padx=5)
        f_icon_btns = ttk.Frame(f_basic)
        f_icon_btns.grid(row=1, column=3, columnspan=2, sticky="w", padx=3)
        ttk.Button(f_icon_btns, text="选图裁切", command=self.pick_icon).pack(side="left", padx=(0, 3))
        ttk.Button(f_icon_btns, text="取首图", command=self.pick_first_page_as_icon).pack(side="left", padx=(0, 3))
        ttk.Button(f_icon_btns, text="清除", width=5, command=self.clear_icon).pack(side="left")

        ttk.Label(f_basic, text="文件名：").grid(row=2, column=0, sticky="e", padx=5, pady=3)
        ttk.Entry(f_basic, textvariable=self.var_rom_name).grid(row=2, column=1, sticky="we", padx=5)
        ttk.Label(f_basic, text="菜单标题：").grid(row=2, column=2, sticky="e", padx=5)
        ttk.Entry(f_basic, textvariable=self.var_nds_title).grid(row=2, column=3, columnspan=2, sticky="we", padx=5)

        ttk.Label(f_basic, text="目标机型：").grid(row=3, column=0, sticky="e", padx=5, pady=3)
        f_dev = ttk.Frame(f_basic)
        f_dev.grid(row=3, column=1, columnspan=4, sticky="w")
        ttk.Radiobutton(
            f_dev,
            text="DSi（1024×768）",
            variable=self.var_device,
            value="dsi",
            command=self._on_device_changed,
        ).pack(side="left", padx=5)
        ttk.Radiobutton(
            f_dev,
            text="NDSL（768×576）",
            variable=self.var_device,
            value="ndsl",
            command=self._on_device_changed,
        ).pack(side="left", padx=5)

        ttk.Label(f_basic, text="单卷上限：").grid(row=4, column=0, sticky="e", padx=5, pady=(3, 5))
        cb_limit = ttk.Combobox(
            f_basic,
            textvariable=self.var_vol_limit,
            values=list(VOL_LIMIT_PRESETS.keys()),
            state="readonly",
            width=34,
        )
        cb_limit.grid(row=4, column=1, columnspan=2, sticky="we", padx=5, pady=(3, 5))
        cb_limit.bind("<<ComboboxSelected>>", lambda e: self.update_estimate_label())
        ttk.Checkbutton(
            f_basic,
            text="自动分卷",
            variable=self.var_auto_split,
            command=self.update_estimate_label,
        ).grid(row=4, column=3, columnspan=2, sticky="w", padx=5, pady=(3, 5))

    def _show_import_menu(self):
        x = self.btn_import.winfo_rootx()
        y = self.btn_import.winfo_rooty() + self.btn_import.winfo_height()
        try:
            self.import_menu.tk_popup(x, y)
        finally:
            self.import_menu.grab_release()

    def _build_tab_quality(self, parent):
        self.var_crop_enable = tk.BooleanVar(value=True)
        self.var_split_spread = tk.BooleanVar(value=False)
        self.var_threshold = tk.IntVar(value=235)
        self.var_max_crop = tk.IntVar(value=20)
        self.var_padding = tk.IntVar(value=4)
        self.var_max_chroma = tk.IntVar(value=18)
        self.var_ignore_edge_noise = tk.BooleanVar(value=False)

        self.var_enhance_enable = tk.BooleanVar(value=False)
        self.var_white_point = tk.IntVar(value=230)
        self.var_black_point = tk.IntVar(value=25)

        f_crop = ttk.LabelFrame(parent, text="裁切与跨页", padding=8)
        f_crop.pack(fill="x", pady=(0, 8))

        ttk.Checkbutton(
            f_crop,
            text="自动切白边",
            variable=self.var_crop_enable,
            command=self._notify_preview_changed,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=6, pady=3)
        ttk.Checkbutton(
            f_crop,
            text="拆分跨页（先右后左）",
            variable=self.var_split_spread,
            command=self._on_spread_toggled,
        ).grid(row=0, column=2, columnspan=4, sticky="w", padx=6, pady=3)

        ttk.Label(f_crop, text="白色阈值(180~250)：").grid(row=1, column=0, sticky="e", padx=6, pady=4)
        ttk.Spinbox(f_crop, from_=180, to=250, textvariable=self.var_threshold, width=7).grid(row=1, column=1, sticky="w")

        ttk.Label(f_crop, text="最大裁切(%)：").grid(row=1, column=2, sticky="e", padx=6, pady=4)
        ttk.Spinbox(f_crop, from_=5, to=35, textvariable=self.var_max_crop, width=7).grid(row=1, column=3, sticky="w")

        ttk.Label(f_crop, text="安全留白(px)：").grid(row=1, column=4, sticky="e", padx=6, pady=4)
        ttk.Spinbox(f_crop, from_=0, to=30, textvariable=self.var_padding, width=7).grid(row=1, column=5, sticky="w")

        ttk.Label(f_crop, text="色彩容差(0~60)：").grid(row=2, column=0, sticky="e", padx=6, pady=4)
        ttk.Spinbox(f_crop, from_=0, to=60, textvariable=self.var_max_chroma, width=7).grid(row=2, column=1, sticky="w")

        ttk.Checkbutton(
            f_crop,
            text="忽略外圈1%黑缝（扫描件）",
            variable=self.var_ignore_edge_noise,
            command=self._notify_preview_changed,
        ).grid(row=2, column=2, columnspan=4, sticky="w", padx=6, pady=4)

        f_enh = ttk.LabelFrame(parent, text="去底灰（黑白漫）", padding=8)
        f_enh.pack(fill="x", pady=(0, 10))

        ttk.Checkbutton(
            f_enh,
            text="开启去底灰",
            variable=self.var_enhance_enable,
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=6, pady=4)

        ttk.Label(f_enh, text="白场(200~250)：").grid(row=1, column=0, sticky="e", padx=6, pady=6)
        ttk.Spinbox(f_enh, from_=200, to=250, textvariable=self.var_white_point, width=7).grid(row=1, column=1, sticky="w")

        ttk.Label(f_enh, text="暗部(0~80)：").grid(row=1, column=2, sticky="e", padx=6, pady=6)
        ttk.Spinbox(f_enh, from_=0, to=80, textvariable=self.var_black_point, width=7).grid(row=1, column=3, sticky="w")

        f_prev = ttk.Frame(parent)
        f_prev.pack(fill="x", pady=4)
        ttk.Button(f_prev, text="预览效果", command=self.open_crop_preview).pack(side="left", ipadx=10, ipady=4)

    def _build_tab_keys(self, parent):
        f_keys = ttk.LabelFrame(parent, text="常规按键", padding=8)
        f_keys.pack(fill="x", pady=(0, 8))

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
            ttk.Label(f_keys, text=text).grid(row=r, column=c, sticky="e", padx=10, pady=5)
            ttk.Combobox(
                f_keys,
                textvariable=self.key_vars[k],
                values=key_names,
                state="readonly",
                width=20,
            ).grid(row=r, column=c + 1, sticky="w", padx=6, pady=5)

        f_feel = ttk.LabelFrame(parent, text="倍率与移速", padding=8)
        f_feel.pack(fill="x", pady=(0, 8))

        self.var_default_zoom = tk.StringVar(value="4.0x")
        self.var_pan_slow = tk.IntVar(value=3)
        self.var_pan_mid = tk.IntVar(value=6)
        self.var_pan_fast = tk.IntVar(value=9)

        ttk.Label(f_feel, text="默认倍率：").grid(row=0, column=0, sticky="e", padx=8, pady=5)
        self.cb_default_zoom = ttk.Combobox(
            f_feel,
            textvariable=self.var_default_zoom,
            values=ZOOM_OPTIONS_DSI,
            state="readonly",
            width=10,
        )
        self.cb_default_zoom.grid(row=0, column=1, sticky="w", padx=5, pady=5)

        ttk.Label(f_feel, text="移速(慢/中/快)：").grid(row=0, column=2, sticky="e", padx=8, pady=5)
        f_pan = ttk.Frame(f_feel)
        f_pan.grid(row=0, column=3, sticky="w", padx=5, pady=5)
        ttk.Spinbox(f_pan, from_=1, to=20, textvariable=self.var_pan_slow, width=4).pack(side="left", padx=(0, 3))
        ttk.Label(f_pan, text="/").pack(side="left")
        ttk.Spinbox(f_pan, from_=1, to=20, textvariable=self.var_pan_mid, width=4).pack(side="left", padx=3)
        ttk.Label(f_pan, text="/").pack(side="left")
        ttk.Spinbox(f_pan, from_=1, to=20, textvariable=self.var_pan_fast, width=4).pack(side="left", padx=(3, 0))

        ttk.Label(
            parent,
            text="SELECT 跳转 · START 锁定（十字键平移 / L,R 翻页 / A,B 缩放 / X,Y 移速）",
            foreground="#2b5b84",
            justify="left",
        ).pack(anchor="w", padx=4, pady=2)

    def _notify_preview_changed(self):
        if self.preview_win and self.preview_win.winfo_exists():
            self.preview_win.on_main_params_changed()

    def _on_spread_toggled(self):
        self.update_estimate_label()
        self._notify_preview_changed()

    def _on_device_changed(self):
        dev = self.var_device.get()
        opts = ZOOM_OPTIONS_DSI if dev == "dsi" else ZOOM_OPTIONS_NDSL
        self.cb_default_zoom["values"] = opts
        if self.var_default_zoom.get() not in opts:
            self.var_default_zoom.set(opts[-1])
        self.update_estimate_label()
        self._notify_preview_changed()

    def get_vol_limit_mb(self) -> int:
        return VOL_LIMIT_PRESETS.get(self.var_vol_limit.get(), 1950)

    def estimate_size_mb(self, total_pages: int) -> float:
        dev = self.var_device.get()
        mb_per_page = 1.97 if dev == "dsi" else 1.32
        return total_pages * mb_per_page + (0.8 if total_pages > 0 else 0.0)

    def update_estimate_label(self):
        total_ch = len(self.chapters)
        total_p = sum(ch["pages"] for ch in self.chapters)
        est_mb = self.estimate_size_mb(total_p)
        limit_mb = self.get_vol_limit_mb()
        spread_note = "(未含跨页)" if self.var_split_spread.get() and total_p > 0 else ""

        if total_p == 0:
            self.lbl_chap_summary.config(text=f"0 话 0 页 · 上限 {limit_mb} MB", foreground="#333333")
            return

        if est_mb > limit_mb:
            est_parts = max(2, int((est_mb + limit_mb - 1) // limit_mb))
            if self.var_auto_split.get():
                self.lbl_chap_summary.config(
                    text=f"{total_ch} 话 {total_p} 页 · 约 {est_mb:.0f} MB{spread_note} → 约 {est_parts} 卷",
                    foreground="#1565c0",
                )
            else:
                self.lbl_chap_summary.config(
                    text=f"{total_ch} 话 {total_p} 页 · 约 {est_mb:.0f} MB{spread_note} > {limit_mb} MB",
                    foreground="#c62828",
                )
        else:
            self.lbl_chap_summary.config(
                text=f"{total_ch} 话 {total_p} 页 · 约 {est_mb:.0f} MB{spread_note} / {limit_mb} MB",
                foreground="#2e7d32",
            )

    def refresh_chapter_list(self, select_indices=None):
        self.chap_tree.delete(*self.chap_tree.get_children())
        for idx, ch in enumerate(self.chapters):
            self.chap_tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(ch["name"], f"{ch['pages']} 页"),
            )
        if select_indices:
            valid_iids = [str(i) for i in select_indices if 0 <= i < len(self.chapters)]
            if valid_iids:
                self.chap_tree.selection_set(valid_iids)
                self.chap_tree.see(valid_iids[0])
        self.update_estimate_label()
        if self.preview_win and self.preview_win.winfo_exists():
            self.preview_win.refresh_pool_and_pick(random_pick=False)

    def _append_chapters_with_dedup(self, incoming: list):
        if not incoming:
            return
        existing_keys = {chapter_unique_key(ch) for ch in self.chapters}
        dups = []
        uniques = []
        seen_new = set()

        for ch in incoming:
            key = chapter_unique_key(ch)
            if key in existing_keys or key in seen_new:
                dups.append(ch)
            else:
                uniques.append(ch)
                seen_new.add(key)

        if dups:
            sample_names = "\n".join(f"• {c['name']}（{c['pages']} 页）" for c in dups[:5])
            if len(dups) > 5:
                sample_names += f"\n……等共 {len(dups)} 个重复章节"
            skip = messagebox.askyesno(
                "检测到重复导入",
                f"以下章节与列表中已有项来自相同路径：\n\n{sample_names}\n\n"
                f"是否自动跳过这些重复章节？\n"
                f"• 点击【是】：仅导入 {len(uniques)} 个新章节（推荐）\n"
                f"• 点击【否】：保留重复项全部导入",
            )
            if skip:
                self.chapters.extend(uniques)
            else:
                self.chapters.extend(incoming)
        else:
            self.chapters.extend(incoming)
        self.refresh_chapter_list()

    def add_folder(self):
        d = filedialog.askdirectory(title="选择漫画文件夹（自动识别子目录、散图目录或 PDF/EPUB/ZIP 合集）")
        if not d:
            return
        try:
            found = scan_dir_chapters(d)
            if not found:
                messagebox.showwarning("未找到漫画", "该文件夹下未检测到图片、PDF、ZIP/CBZ 或 EPUB 文件。")
                return
            self._append_chapters_with_dedup(found)
            if not self.var_icon.get().strip():
                self.cropped_icon_img = None
                self.cropped_icon_label = None
                for ext in ("png", "jpg", "jpeg", "webp", "bmp"):
                    p = os.path.join(d, f"icon.{ext}")
                    if os.path.isfile(p):
                        self.var_icon.set(p)
                        break
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def add_files(self):
        img_patterns = " ".join(f"*{ext}" for ext in sorted(IMG_EXTS))
        paths = filedialog.askopenfilenames(
            title="选择漫画文件（支持多选 PDF / EPUB / ZIP / CBZ / 图片）",
            filetypes=[
                ("所有支持的漫画文件", f"*.pdf *.epub *.zip *.cbz {img_patterns}"),
                ("漫画包 / 文档 (PDF/EPUB/ZIP/CBZ)", "*.pdf *.epub *.zip *.cbz"),
                ("漫画图片", img_patterns),
            ]
        )
        if not paths:
            return
        try:
            found = scan_mixed_files(list(paths))
            if not found:
                messagebox.showwarning("提示", "所选文件中未检测到有效漫画页面。")
                return
            self._append_chapters_with_dedup(found)
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def _get_selected_indices(self):
        return sorted(int(iid) for iid in self.chap_tree.selection())

    def move_chapter(self, delta: int):
        indices = self._get_selected_indices()
        if len(indices) != 1:
            return
        idx = indices[0]
        new_idx = idx + delta
        if 0 <= new_idx < len(self.chapters):
            self.chapters[idx], self.chapters[new_idx] = self.chapters[new_idx], self.chapters[idx]
            self.refresh_chapter_list(select_indices=[new_idx])

    def remove_chapter(self):
        indices = self._get_selected_indices()
        if not indices:
            return
        for idx in reversed(indices):
            del self.chapters[idx]
        self.refresh_chapter_list()

    def clear_chapters(self):
        self.chapters.clear()
        self.refresh_chapter_list()

    def pick_out_dir(self):
        d = filedialog.askdirectory(title="选择生成后的 .nds 保存目录")
        if d:
            self.var_out_dir.set(d)

    def pick_icon(self):
        p = filedialog.askopenfilename(
            title="选择封面图标图片（选定后将进入可视化裁切）",
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.webp *.bmp"), ("所有文件", "*.*")]
        )
        if not p:
            return
        try:
            with Image.open(p) as im:
                img = im.convert("RGB")

            def _apply(cropped_img):
                label = f"[已裁切] {os.path.basename(p)}"
                self.cropped_icon_img = cropped_img
                self.cropped_icon_label = label
                self.var_icon.set(label)

            IconCropDialog(self.root, img, _apply)
        except Exception as e:
            messagebox.showerror("打开图片失败", str(e))

    def pick_first_page_as_icon(self):
        if not self.chapters or not self.chapters[0]["items"]:
            messagebox.showwarning("提示", "请先导入漫画章节，再提取第 1 话第 1 页作为封面！")
            return
        try:
            first_chap = self.chapters[0]
            first_item = first_chap["items"][0]
            img = load_chapter_page_image(first_chap, first_item)

            def _apply(cropped_img):
                label = f"[已裁切·首图] {first_chap['name']}"
                self.cropped_icon_img = cropped_img
                self.cropped_icon_label = label
                self.var_icon.set(label)

            IconCropDialog(self.root, img, _apply)
        except Exception as e:
            messagebox.showerror("提取首图失败", str(e))

    def clear_icon(self):
        self.cropped_icon_img = None
        self.cropped_icon_label = None
        self.var_icon.set("")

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
            saved_limit = cfg.get("vol_limit", "")
            if saved_limit in VOL_LIMIT_PRESETS:
                self.var_vol_limit.set(saved_limit)
            elif saved_limit:
                for label in VOL_LIMIT_PRESETS:
                    if saved_limit.startswith(label.split("（", 1)[0]):
                        self.var_vol_limit.set(label)
                        break
            if "auto_split" in cfg:
                self.var_auto_split.set(bool(cfg["auto_split"]))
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
            if "max_chroma" in cfg:
                self.var_max_chroma.set(int(cfg["max_chroma"]))
            if "ignore_edge_noise" in cfg:
                self.var_ignore_edge_noise.set(bool(cfg["ignore_edge_noise"]))
            if "enhance_enable" in cfg:
                self.var_enhance_enable.set(bool(cfg["enhance_enable"]))
            if "white_point" in cfg:
                self.var_white_point.set(int(cfg["white_point"]))
            if "black_point" in cfg:
                self.var_black_point.set(int(cfg["black_point"]))
            if cfg.get("default_zoom") in ZOOM_OPTIONS_DSI:
                self.var_default_zoom.set(cfg["default_zoom"])
            if "pan_slow" in cfg:
                self.var_pan_slow.set(int(cfg["pan_slow"]))
            if "pan_mid" in cfg:
                self.var_pan_mid.set(int(cfg["pan_mid"]))
            if "pan_fast" in cfg:
                self.var_pan_fast.set(int(cfg["pan_fast"]))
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
                "vol_limit": self.var_vol_limit.get(),
                "auto_split": self.var_auto_split.get(),
                "crop_enable": self.var_crop_enable.get(),
                "split_spread": self.var_split_spread.get(),
                "threshold": self.var_threshold.get(),
                "max_crop": self.var_max_crop.get(),
                "padding": self.var_padding.get(),
                "max_chroma": self.var_max_chroma.get(),
                "ignore_edge_noise": self.var_ignore_edge_noise.get(),
                "enhance_enable": self.var_enhance_enable.get(),
                "white_point": self.var_white_point.get(),
                "black_point": self.var_black_point.get(),
                "default_zoom": self.var_default_zoom.get(),
                "pan_slow": self.var_pan_slow.get(),
                "pan_mid": self.var_pan_mid.get(),
                "pan_fast": self.var_pan_fast.get(),
                "keys": {k: v.get() for k, v in self.key_vars.items()},
            }
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def on_close(self):
        if self._building:
            if not messagebox.askyesno("正在打包", "后台仍在生成 .nds 文件，现在关闭可能会中断任务。确定退出吗？"):
                return
        self._closing = True
        self.save_config()
        self.root.destroy()

    def open_crop_preview(self):
        if not self.chapters or not any(ch["items"] for ch in self.chapters):
            messagebox.showwarning("提示", "请先在【图源与输出】页导入漫画！")
            return

        if self.preview_win and self.preview_win.winfo_exists():
            self.preview_win.lift()
            self.preview_win.refresh_pool_and_pick(random_pick=False)
            return

        self.preview_win = QualityZoomPreviewDialog(self)

    def open_help(self):
        if self.help_win and self.help_win.winfo_exists():
            self.help_win.lift()
            return

        win = tk.Toplevel(self.root)
        win.title("帮助")
        w = min(int(round(680 * self.dpi_scale)), int(self.root.winfo_screenwidth() * 0.90))
        h = min(int(round(560 * self.dpi_scale)), int(self.root.winfo_screenheight() * 0.86))
        win.geometry(f"{w}x{h}")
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

        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(0, 10))

    def _safe_after(self, fn):
        if self._closing:
            return
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def log(self, msg):
        def _append():
            if self._closing:
                return
            try:
                self.log_text.config(state="normal")
                self.log_text.insert("end", msg + "\n")
                self.log_text.see("end")
                self.log_text.config(state="disabled")
            except Exception:
                pass
        self._safe_after(_append)

    def set_progress(self, val, maximum=None):
        def _upd():
            if self._closing:
                return
            try:
                if maximum is not None:
                    self.progress["maximum"] = maximum
                self.progress["value"] = val
            except Exception:
                pass
        self._safe_after(_upd)

    def _read_int_field(self, var, label: str, lo: int, hi: int) -> int:
        try:
            val = int(var.get())
        except Exception:
            raise ValueError(f"【{label}】请输入 {lo}~{hi} 之间的整数。")
        if not (lo <= val <= hi):
            raise ValueError(f"【{label}】超出有效范围（当前：{val}，允许：{lo}~{hi}）。")
        return val

    def start_build(self):
        if self._building:
            return
        if not self.chapters:
            messagebox.showerror("提示", "请先导入漫画！")
            return

        out_dir = self.var_out_dir.get().strip()
        if not out_dir or not os.path.isdir(out_dir):
            messagebox.showerror("提示", "请先选择有效的输出保存位置！")
            return

        try:
            threshold = self._read_int_field(self.var_threshold, "白色阈值", 180, 250)
            max_crop = self._read_int_field(self.var_max_crop, "最大裁切(%)", 5, 35)
            padding = self._read_int_field(self.var_padding, "安全留白(px)", 0, 30)
            max_chroma = self._read_int_field(self.var_max_chroma, "色彩容差", 0, 60)
            white_point = self._read_int_field(self.var_white_point, "白场", 200, 250)
            black_point = self._read_int_field(self.var_black_point, "暗部", 0, 80)
            p_slow = self._read_int_field(self.var_pan_slow, "锁定移速(慢)", 1, 30)
            p_mid = self._read_int_field(self.var_pan_mid, "锁定移速(中)", 1, 30)
            p_fast = self._read_int_field(self.var_pan_fast, "锁定移速(快)", 1, 30)
        except ValueError as e:
            messagebox.showerror("参数错误", str(e))
            return

        enhance_enable = bool(self.var_enhance_enable.get())
        if enhance_enable and white_point < black_point + 30:
            messagebox.showerror("参数错误", f"【白场】({white_point}) 需至少比【暗部】({black_point}) 大 30。")
            return

        sorted_pans = sorted((p_slow, p_mid, p_fast))
        pan_auto_sorted = (sorted_pans != [p_slow, p_mid, p_fast])
        p_slow, p_mid, p_fast = sorted_pans

        auto_split = bool(self.var_auto_split.get())
        split_spread = bool(self.var_split_spread.get())
        limit_mb = self.get_vol_limit_mb()
        total_pages = sum(ch["pages"] for ch in self.chapters)
        est_mb = self.estimate_size_mb(total_pages)

        if not auto_split:
            if len(self.chapters) > 256:
                messagebox.showerror("超出章节上限", "未开启自动分卷时，单卷最多支持 256 个章节。\n请勾选【自动分卷】或精简列表。")
                return
            if est_mb > 3950:
                messagebox.showerror("超出 4GB 硬上限", f"预估体积约 {est_mb:.0f} MB，已超过 NDS 格式 4GB 硬上限！\n请勾选【自动分卷】或减少章节数。")
                return
            if est_mb > limit_mb:
                if not messagebox.askyesno(
                    "超出单卷上限提醒",
                    f"预估体积约 {est_mb:.0f} MB，已超过当前设定的 {limit_mb} MB 上限。\n\n"
                    f"是否自动开启【分卷打包】继续生成？\n（点击【否】将取消本次打包）"
                ):
                    return
                self.var_auto_split.set(True)
                auto_split = True
                self.update_estimate_label()
            elif split_spread:
                if not messagebox.askyesno(
                    "跨页拆分提示",
                    f"当前处于单卷模式且开启了【自动拆分跨页】。\n"
                    f"跨页拆分会使实际页数增加，若最终体积超过 {limit_mb} MB 封装将中止。\n"
                    f"确定仍以单卷模式继续吗？"
                ):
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

        icon_text = self.var_icon.get().strip()
        if icon_text and self.cropped_icon_img is not None and icon_text == self.cropped_icon_label:
            icon_snapshot = self.cropped_icon_img.copy()
        else:
            if not icon_text or icon_text != self.cropped_icon_label:
                self.cropped_icon_img = None
                self.cropped_icon_label = None
            icon_snapshot = icon_text

        zoom_opts = ZOOM_OPTIONS_DSI if dev == "dsi" else ZOOM_OPTIONS_NDSL
        def_zoom_str = self.var_default_zoom.get()
        def_zoom_idx = zoom_opts.index(def_zoom_str) if def_zoom_str in zoom_opts else (len(zoom_opts) - 1)
        rom_name = sanitize_filename(self.var_rom_name.get(), fallback=f"comic-{dev}")
        nds_title_base = self.var_nds_title.get().strip() or rom_name

        build_opts = {
            "chapters": [dict(ch, items=list(ch["items"])) for ch in self.chapters],
            "out_dir": out_dir,
            "dev": dev,
            "tpl_path": tpl_path,
            "limit_mb": limit_mb,
            "auto_split": auto_split,
            "icon_source": icon_snapshot,
            "enable_crop": bool(self.var_crop_enable.get()),
            "split_spread": split_spread,
            "threshold": threshold,
            "max_ratio": max_crop / 100.0,
            "padding": padding,
            "max_chroma": max_chroma,
            "ignore_edge_noise": bool(self.var_ignore_edge_noise.get()),
            "enhance_enable": enhance_enable,
            "white_point": white_point,
            "black_point": black_point,
            "key_vals": [
                NDS_KEYS[self.key_vars["zoom_in"].get()],
                NDS_KEYS[self.key_vars["zoom_out"].get()],
                NDS_KEYS[self.key_vars["next_page"].get()],
                NDS_KEYS[self.key_vars["prev_page"].get()],
                NDS_KEYS[self.key_vars["next_chap"].get()],
                NDS_KEYS[self.key_vars["prev_chap"].get()],
                p_slow,
                p_mid,
                p_fast,
                def_zoom_idx,
            ],
            "pan_auto_sorted": pan_auto_sorted,
            "rom_name": rom_name,
            "nds_title_base": nds_title_base,
        }

        self.save_config()
        self._building = True
        self.btn_start.config(state="disabled")
        self.log_text.config(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.config(state="disabled")

        threading.Thread(
            target=self._worker,
            args=(build_opts,),
            daemon=True,
        ).start()

    def _worker(self, opts: dict):
        payload_path = None
        payload_fh = None
        pdf_cache = {}
        pdf_lock = threading.Lock()
        thread_local = threading.local()
        opened_zips_lock = threading.Lock()
        all_zip_caches = []

        def _get_thread_zip_cache():
            cache = getattr(thread_local, "zip_cache", None)
            if cache is None:
                cache = {}
                thread_local.zip_cache = cache
                with opened_zips_lock:
                    all_zip_caches.append(cache)
            return cache

        def _close_chapter_handles(chap_path: str, ctype: str):
            if ctype in ("zip", "epub"):
                with opened_zips_lock:
                    for cache in all_zip_caches:
                        zf = cache.pop(chap_path, None)
                        if zf is not None:
                            try:
                                zf.close()
                            except Exception:
                                pass
            elif ctype == "pdf":
                with pdf_lock:
                    doc = pdf_cache.pop(chap_path, None)
                    if doc is not None:
                        try:
                            doc.close()
                        except Exception:
                            pass

        try:
            chapters_snapshot = opts["chapters"]
            out_dir = opts["out_dir"]
            dev = opts["dev"]
            tpl_path = opts["tpl_path"]
            limit_mb = opts["limit_mb"]
            auto_split = opts["auto_split"]
            icon_source = opts["icon_source"]

            scale = 4 if dev == "dsi" else 3
            full_w, full_h = 256 * scale, 192 * scale
            total_pages = sum(ch["pages"] for ch in chapters_snapshot)

            self.set_progress(0, total_pages + 1)
            workers = min(8, max(2, os.cpu_count() or 4))
            self.log(f"开始：{len(chapters_snapshot)} 话 {total_pages} 页，{workers} 线程，上限 {limit_mb} MB")
            if opts["pan_auto_sorted"]:
                p_s, p_m, p_f = opts["key_vals"][6:9]
                self.log(f"移速已排序：{p_s} / {p_m} / {p_f}")

            enable_crop = opts["enable_crop"]
            split_spread = opts["split_spread"]
            threshold = opts["threshold"]
            max_ratio = opts["max_ratio"]
            padding = opts["padding"]
            max_chroma = opts["max_chroma"]
            ignore_edge_noise = opts["ignore_edge_noise"]
            enhance_enable = opts["enhance_enable"]
            white_point = opts["white_point"]
            black_point = opts["black_point"]
            key_vals = opts["key_vals"]
            rom_name = opts["rom_name"]
            nds_title_base = opts["nds_title_base"]

            limit_bytes = int(limit_mb * 1024 * 1024)
            tpl_size = os.path.getsize(tpl_path)
            base_overhead = tpl_size + 512 * 1024
            approx_page_bytes = (256 * 192 + 512 * 384 + full_w * full_h) * 2 + 256
            max_pages_per_chunk = min(999, max(1, (limit_bytes - base_overhead) // approx_page_bytes))

            done_lock = threading.Lock()
            done_count = [0]

            fd, payload_path = tempfile.mkstemp(prefix=".ndsmm_payload_", suffix=".tmp", dir=out_dir)
            payload_fh = os.fdopen(fd, "wb")

            def process_one_item(chap, item_idx, item):
                try:
                    zcache = _get_thread_zip_cache()
                    img = load_chapter_page_image(
                        chap,
                        item,
                        zip_cache=zcache if chap["type"] in ("zip", "epub") else None,
                        pdf_cache=pdf_cache if chap["type"] == "pdf" else None,
                        pdf_lock=pdf_lock if chap["type"] == "pdf" else None,
                    )
                except Exception as exc:
                    raise RuntimeError(f"[{chap['name']}] 第 {item_idx + 1} 页 ({item}) 读取失败：{exc}") from exc

                sub_imgs = []
                if split_spread and img.width > img.height * 1.15:
                    mid = img.width // 2
                    sub_imgs.append(img.crop((mid, 0, img.width, img.height)))
                    sub_imgs.append(img.crop((0, 0, mid, img.height)))
                else:
                    sub_imgs.append(img)

                out_pages = []
                for sub in sub_imgs:
                    sub = auto_crop_white_margins(
                        sub, enable_crop, threshold, 0.003, padding, max_ratio,
                        max_chroma=max_chroma, ignore_edge_noise=ignore_edge_noise,
                    )
                    sub = enhance_manga_contrast(sub, enhance_enable, black_point, white_point)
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

            def _write_payload_file(data: bytes):
                rel_start = payload_fh.tell()
                payload_fh.write(data)
                raw_len = len(data)
                pad_n = align_up(raw_len, 4) - raw_len
                if pad_n:
                    payload_fh.write(b"\x00" * pad_n)
                return rel_start, raw_len

            vol_chapters_meta = []
            vol_bytes = base_overhead
            vol_idx = 1
            produced_files = []

            def flush_volume(is_final: bool):
                nonlocal vol_chapters_meta, vol_bytes, vol_idx, payload_fh
                if not vol_chapters_meta:
                    return
                payload_fh.flush()
                payload_fh.close()
                payload_fh = None

                if is_final and vol_idx == 1:
                    out_path = os.path.join(out_dir, f"{rom_name}.nds")
                    title = nds_title_base
                else:
                    out_path = os.path.join(out_dir, f"{rom_name}-Part{vol_idx:02d}.nds")
                    title = f"{nds_title_base}/Part {vol_idx:02d}"

                rom_id = (zlib.crc32(f"{rom_name}|{title}|{vol_idx}|{len(vol_chapters_meta)}".encode("utf-8")) & 0xFFFFFFFF) or 1
                keys_cfg = (" ".join(str(v) for v in key_vals) + f" {rom_id:08x}\n").encode("ascii")
                root_files = [("keys.cfg", keys_cfg)]

                self.log(f"封装 {os.path.basename(out_path)}（{len(vol_chapters_meta)} 话）...")
                pack_nds_rom_streaming(
                    tpl_path, out_path, root_files, vol_chapters_meta,
                    payload_path, icon_source, title,
                )
                sz_mb = os.path.getsize(out_path) / (1024 * 1024)
                produced_files.append((out_path, sz_mb))
                self.log(f"完成：{os.path.basename(out_path)}（{sz_mb:.2f} MB）")

                vol_chapters_meta = []
                vol_bytes = base_overhead
                vol_idx += 1

                if not is_final:
                    payload_fh = open(payload_path, "wb")

            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                for chap in chapters_snapshot:
                    try:
                        futures = [
                            executor.submit(process_one_item, chap, idx, it)
                            for idx, it in enumerate(chap["items"])
                        ]
                        chap_pages = []
                        for fut in futures:
                            chap_pages.extend(fut.result())
                    finally:
                        _close_chapter_handles(chap["path"], chap["type"])

                    chunk_limit = max_pages_per_chunk if auto_split else 999
                    chunks = [
                        chap_pages[i:i + chunk_limit]
                        for i in range(0, len(chap_pages), chunk_limit)
                    ]
                    del chap_pages

                    for c_i, chunk in enumerate(chunks, start=1):
                        chunk_bytes = sum(
                            align_up(len(tb), 4) + align_up(len(mb), 4) + align_up(len(fb), 4) + 128
                            for tb, mb, fb in chunk
                        )
                        need_split = bool(vol_chapters_meta) and (
                            (vol_bytes + chunk_bytes > limit_bytes) or (len(vol_chapters_meta) >= 256)
                        )
                        if need_split:
                            if not auto_split:
                                raise ValueError(
                                    f"实际体积已超过单卷上限 {limit_mb} MB（或 256 章节上限），请勾选【自动分卷】！"
                                )
                            flush_volume(is_final=False)
                        elif not auto_split and (vol_bytes + chunk_bytes > 0xFFFFFFFF):
                            raise ValueError("实际体积已超过 NDS ROM 4GB 硬上限，请开启【自动分卷打包】！")

                        files_meta = []
                        for p_num, (thumb_b, mid_b, full_b) in enumerate(chunk, start=1):
                            rs, rl = _write_payload_file(thumb_b)
                            files_meta.append((f"page{p_num:03d}_thumb.bin", rs, rl))
                            rs, rl = _write_payload_file(mid_b)
                            files_meta.append((f"page{p_num:03d}_mid.bin", rs, rl))
                            rs, rl = _write_payload_file(full_b)
                            files_meta.append((f"page{p_num:03d}_full.bin", rs, rl))

                        chap_code = f"{len(vol_chapters_meta) + 1:04d}"
                        vol_chapters_meta.append((chap_code, files_meta))
                        vol_bytes += chunk_bytes

                        part_hint = f" (分段{c_i}/{len(chunks)})" if len(chunks) > 1 else ""
                        self.log(f"[完成] {vol_idx:02d}-{chap_code} ← {chap['name']}{part_hint}（{len(chunk)} 页）")

            flush_volume(is_final=True)
            self.set_progress(total_pages + 1)

            summary_lines = "\n".join(f"• {os.path.basename(p)}（{mb:.2f} MB）" for p, mb in produced_files)
            self.log(f"全部完成（{len(produced_files)} 个文件）")
            self._safe_after(
                lambda: messagebox.showinfo(
                    "制作成功",
                    f"共成功生成 {len(produced_files)} 个 .nds 文件（位于 {out_dir}）：\n\n{summary_lines}",
                )
            )
        except Exception as e:
            self.log(f"出错：{e}")
            err_text = str(e)
            self._safe_after(lambda: messagebox.showerror("制作失败", err_text))
        finally:
            if payload_fh is not None:
                try:
                    payload_fh.close()
                except Exception:
                    pass
            if payload_path and os.path.exists(payload_path):
                try:
                    os.remove(payload_path)
                except OSError:
                    pass
            with opened_zips_lock:
                for cache in all_zip_caches:
                    for zf in list(cache.values()):
                        try:
                            zf.close()
                        except Exception:
                            pass
                    cache.clear()
            with pdf_lock:
                for doc in list(pdf_cache.values()):
                    try:
                        doc.close()
                    except Exception:
                        pass
                pdf_cache.clear()
            self._building = False
            self._safe_after(lambda: self.btn_start.config(state="normal") if not self._closing else None)

if __name__ == "__main__":
    enable_windows_dpi_awareness()
    root = tk.Tk()
    app = MangaMakerApp(root)
    root.mainloop()

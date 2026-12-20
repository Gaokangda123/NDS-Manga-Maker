import glob
import json
import os
import random
import re
import struct
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import numpy as np
from PIL import Image, ImageTk

EXTS = [
    "*.jpg", "*.jpeg", "*.png", "*.bmp", "*.webp",
    "*.tiff", "*.tif", "*.gif", "*.avif", "*.heic",
]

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
    "START 键": 1 << 3,
}

HELP_TABS = [
    (
        "1. 文件夹与图标规则",
        """【一、漫画图源文件夹建立规则】

1. 目录结构（必须严格遵守）
你需要先建一个“卷文件夹”（名字随意，例如：妖精的旋律Vol01），里面再按章节建立【4 位纯数字】命名的子文件夹，把每一话的图片放进去：

   妖精的旋律Vol01/           ← 软件里选择这个文件夹
   ├── icon.jpg              ← 可选，封面图标
   ├── 0001/                 ← 第 1 话（必须是 4 位纯数字）
   │   ├── 001.jpg
   │   ├── 002.jpg
   │   └── ...
   ├── 0002/                 ← 第 2 话
   └── 0010/                 ← 也可以按 0010、0020 编号，方便中间插番外

2. 章节命名规则
• 文件夹名必须是严格的 4 位纯数字（如 0001、0010、0105）。
• 程序会自动按数字从小到大排序；非 4 位数字的文件夹（如“番外”、“封面”）会被自动忽略。
• 单卷最多支持 256 个章节。

3. 图片命名与格式规则
• 支持格式：JPG、JPEG、PNG、BMP、WEBP、TIFF、GIF、AVIF、HEIC。
• 自动自然排序：1.jpg、2.jpg、10.jpg 会按 1 → 2 → 10 正确排列，不会乱序。
• 自动旋转：直接放入正常的竖版单页漫画图即可，程序会自动旋转以适配 NDS 竖持双屏阅读。


【二、封面图标（icon）规则】

1. 自动识别方式
在“漫画卷文件夹”根目录放一张名为 icon.jpg 或 icon.png（也支持 jpeg/webp/bmp）的图片，点击“浏览”选好漫画文件夹后，软件会自动识别并填入图标路径。

2. 手动选择方式
也可以直接点击“封面图标”右侧的【浏览...】按钮，选择电脑任意位置的图片。

3. 图像转换规则与建议
• 程序会自动把图片【居中裁切为正方形】→ 缩放到 NDS 标准的 32×32 像素 → 量化为 15 色调色板。
• 建议挑选主角居中、构图简洁、对比度较高的封面图，在掌机菜单里会最清晰。
• 如果留空不选，则保留默认的自制程序图标。"""
    ),
    (
        "2. 界面选项说明",
        """【1. 漫画与输出设置】

• 漫画卷文件夹：选择包含 0001、0002 等 4 位数字章节文件夹的上级目录。
• 输出保存位置：生成后的 .nds 文件存放路径（软件会自动记住上次的路径与参数）。
• 封面图标(可选)：显示在烧录卡或 TWiLight Menu++ 列表中的 32×32 小图标。
• 输出文件名：最终生成的 ROM 文件名，软件会自动补全 .nds 后缀，非法符号会自动替换为下划线。
• NDS菜单标题：在掌机游戏列表里显示的标题（支持中文和英文，用 / 换行，最多 3 行）。
• 目标机型（请务必按实际掌机选择）：
  - DSi / DSi LL（1024×768 超清）：利用 16MB 内存，支持 5 档缩放（1.5x~4.0x）。注意：不可在 NDSL 上运行！
  - NDSL / 饭盒（768×576 高清）：适配 4MB 内存，支持 4 档缩放（1.5x~3.0x），DSi 也可兼容运行。


【2. 自动切白边设置】

• 开启自动裁切漫画白边：勾选即开启，取消勾选则保留原图四周白边。
• 白色阈值（默认 220，范围 180~250）：亮度低于该数值的像素才判定为漫画墨迹。纸底发灰切不干净可调低（如 200）；淡色网点多可调高（如 235）。
• 单边最大裁切%（默认 20%）：安全护栏，防止大面积留白页被过度裁切。
• 安全留白（默认 4 像素）：裁切后向外保留的缓冲像素。
• 🔍 预览裁切效果：选好漫画卷文件夹后，可随机抽取一页并排对比裁切前后的效果，调整参数后点击刷新即可实时查看。


【3. 掌机按键自定义与配置记忆】

• 可通过下拉菜单自由指定 6 个操作的按键（SELECT 键固定保留用于呼出章节/页码跳转菜单）。
• 软件会自动在同级目录保存 config.json，下次打开自动恢复上次的所有偏好设置。"""
    ),
    (
        "3. 掌机操作指南",
        """【掌机握持与阅读方式】

1. 握持姿势
将 NDS / DSi 像看实体书一样【逆时针旋转 90° 竖着拿】：
• 右屏（下屏/触控屏）：显示当前页整页缩略图，同时作为触控放大区。
• 左屏（上屏）：平时显示“下一页”预览；当触控笔按住右屏时，实时显示高清放大画面。

2. 触控高清放大与防抖
• 用触控笔点按或拖动右屏任意位置，左屏同步放大该区域，内置触控防抖死区，按住不动画面稳固不抖动。
• 按住右屏的同时按【放大/缩小】键可实时切换倍率（采用标准双线性抗锯齿缩放，画面干净自然）：
  - DSi 模式：1.5x / 2.0x / 2.5x / 3.0x / 4.0x（5 档）
  - NDSL 模式：1.5x / 2.0x / 2.5x / 3.0x（4 档）

3. 章节与页码快速跳转（SELECT 键）
• 阅读时按掌机上的 SELECT 键，左屏会弹出竖屏正向菜单，显示当前话数与页码：
  - 方向键 上/下：页码 +1 / -1
  - 方向键 右/左：页码 +10 / -10
  - L / R 键：切换上一话 / 下一话
  - A 键：确认跳转
  - B 键 或 SELECT 键：取消并返回阅读

4. 合盖熄屏休眠
• 阅读中途直接合上掌机盖子即可自动熄屏进入低功耗休眠，开盖立刻亮屏继续看。"""
    ),
    (
        "4. 常见问题",
        """Q1：点击生成时提示“没有找到 4 位数字命名的章节文件夹”？
A：请检查选择的路径，必须选“卷文件夹”本身，它的下一级必须直接是 0001、0002 或 0010、0020 这样的 4 位纯数字文件夹。

Q2：在 NDSL 上打开黑屏、白屏或报错？
A：请确认打包时“目标机型”是否误选了 DSi。DSi 版需要 16MB 内存，在只有 4MB 内存的 NDSL 上无法运行，重新选“NDSL / 饭盒”生成即可。

Q3：单卷放多少页比较合适？
A：建议按实体单行本分卷，每卷 150~250 页左右（DSi 版约 120~200 MB，NDSL 版约 80~140 MB）。

Q4：生成的漫画在掌机菜单里没有显示中文标题或图标？
A：部分老旧烧录卡内核不支持中文 Banner 标题，可在“NDS菜单标题”中改用英文或拼音；TWiLight Menu++ 均完美支持中文与自定义图标。"""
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


def natural_sort_key(path):
    name = os.path.basename(path)
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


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
        self.root.title("NDS / DSi 漫画 ROM 本地制作工具")
        self.root.geometry("700x740")
        self.root.resizable(False, False)

        self.app_dir = get_app_dir()
        self.config_path = os.path.join(self.app_dir, "config.json")
        self.help_win = None
        self.preview_win = None
        self.preview_img_path = None
        self.preview_tk_before = None
        self.preview_tk_after = None

        self.build_ui()
        self.load_config()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_ui(self):
        pad = {"padx": 10, "pady": 5}

        f_top = ttk.Frame(self.root)
        f_top.pack(fill="x", padx=10, pady=(8, 2))
        ttk.Label(f_top, text="首次使用请先点击右侧查看完整制作教程与文件夹规范：", foreground="#555555").pack(side="left")
        ttk.Button(f_top, text="📖 使用帮助 / 制作说明", command=self.open_help).pack(side="right")

        # 1. 路径与基础信息
        f_basic = ttk.LabelFrame(self.root, text="1. 漫画与输出设置")
        f_basic.pack(fill="x", **pad)

        self.var_src = tk.StringVar()
        self.var_out_dir = tk.StringVar(value=self.app_dir)
        self.var_icon = tk.StringVar()
        self.var_rom_name = tk.StringVar(value="MyComic-Vol01")
        self.var_nds_title = tk.StringVar(value="我的漫画/Vol.01")
        self.var_device = tk.StringVar(value="dsi")

        self._add_path_row(f_basic, 0, "漫画卷文件夹：", self.var_src, self.pick_src_dir)
        self._add_path_row(f_basic, 1, "输出保存位置：", self.var_out_dir, self.pick_out_dir)
        self._add_path_row(f_basic, 2, "封面图标(可选)：", self.var_icon, self.pick_icon)

        ttk.Label(f_basic, text="输出文件名：").grid(row=3, column=0, sticky="e", padx=5, pady=4)
        ttk.Entry(f_basic, textvariable=self.var_rom_name, width=26).grid(row=3, column=1, sticky="w", padx=5)
        ttk.Label(f_basic, text="（自动加 .nds）").grid(row=3, column=2, sticky="w")

        ttk.Label(f_basic, text="NDS菜单标题：").grid(row=4, column=0, sticky="e", padx=5, pady=4)
        ttk.Entry(f_basic, textvariable=self.var_nds_title, width=26).grid(row=4, column=1, sticky="w", padx=5)
        ttk.Label(f_basic, text="（用 / 分行，最多3行）").grid(row=4, column=2, sticky="w")

        ttk.Label(f_basic, text="目标机型：").grid(row=5, column=0, sticky="e", padx=5, pady=6)
        f_dev = ttk.Frame(f_basic)
        f_dev.grid(row=5, column=1, columnspan=3, sticky="w")
        ttk.Radiobutton(f_dev, text="DSi / DSi LL（1024×768 超清）", variable=self.var_device, value="dsi").pack(side="left", padx=5)
        ttk.Radiobutton(f_dev, text="NDSL / 饭盒（768×576 高清）", variable=self.var_device, value="ndsl").pack(side="left", padx=5)

        # 2. 自动切白边设置
        f_crop = ttk.LabelFrame(self.root, text="2. 自动切白边设置")
        f_crop.pack(fill="x", **pad)

        self.var_crop_enable = tk.BooleanVar(value=True)
        self.var_threshold = tk.IntVar(value=220)
        self.var_max_crop = tk.IntVar(value=20)
        self.var_padding = tk.IntVar(value=4)

        ttk.Checkbutton(f_crop, text="开启自动裁切漫画白边", variable=self.var_crop_enable).grid(row=0, column=0, columnspan=3, sticky="w", padx=8, pady=4)
        ttk.Button(f_crop, text="🔍 预览裁切效果", command=self.open_crop_preview).grid(row=0, column=4, columnspan=2, sticky="e", padx=8, pady=4)

        ttk.Label(f_crop, text="白色阈值(180~250)：").grid(row=1, column=0, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=180, to=250, textvariable=self.var_threshold, width=6).grid(row=1, column=1, sticky="w")

        ttk.Label(f_crop, text="单边最大裁切(%)：").grid(row=1, column=2, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=5, to=35, textvariable=self.var_max_crop, width=6).grid(row=1, column=3, sticky="w")

        ttk.Label(f_crop, text="安全留白(像素)：").grid(row=1, column=4, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=0, to=20, textvariable=self.var_padding, width=6).grid(row=1, column=5, sticky="w")

        # 3. 按键自定义
        f_keys = ttk.LabelFrame(self.root, text="3. 掌机按键自定义（SELECT 键固定用于呼出跳转菜单）")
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
            ttk.Label(f_keys, text=text).grid(row=r, column=c, sticky="e", padx=8, pady=4)
            ttk.Combobox(f_keys, textvariable=self.key_vars[k], values=key_names, state="readonly", width=18).grid(row=r, column=c + 1, sticky="w", padx=5, pady=4)

        # 4. 进度与按钮
        f_run = ttk.Frame(self.root)
        f_run.pack(fill="x", padx=10, pady=8)

        self.btn_start = ttk.Button(f_run, text="开始生成 .nds 文件", command=self.start_build)
        self.btn_start.pack(fill="x", ipady=6)

        self.progress = ttk.Progressbar(self.root, mode="determinate")
        self.progress.pack(fill="x", padx=10, pady=4)

        self.log_text = tk.Text(self.root, height=8, state="disabled", bg="#f7f7f7")
        self.log_text.pack(fill="both", expand=True, padx=10, pady=6)

    def _add_path_row(self, parent, row, label, var, cmd):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="e", padx=5, pady=4)
        ttk.Entry(parent, textvariable=var, width=50).grid(row=row, column=1, columnspan=2, sticky="w", padx=5)
        ttk.Button(parent, text="浏览...", command=cmd, width=8).grid(row=row, column=3, padx=5)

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

    def _collect_all_images(self, src):
        if not src or not os.path.isdir(src):
            return []
        chapters = sorted(
            d for d in os.listdir(src)
            if os.path.isdir(os.path.join(src, d)) and len(d) == 4 and d.isdigit()
        )
        all_imgs = []
        for chap in chapters:
            cdir = os.path.join(src, chap)
            for ext in EXTS:
                all_imgs.extend(glob.glob(os.path.join(cdir, ext)))
                all_imgs.extend(glob.glob(os.path.join(cdir, ext.upper())))
        return sorted(set(all_imgs), key=natural_sort_key)

    def open_crop_preview(self):
        imgs = self._collect_all_images(self.var_src.get().strip())
        if not imgs:
            messagebox.showwarning("提示", "请先选择包含 4 位数字章节文件夹和图片的漫画卷目录！")
            return

        self.preview_img_path = random.choice(imgs)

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
        imgs = self._collect_all_images(self.var_src.get().strip())
        if imgs:
            self.preview_img_path = random.choice(imgs)
            self._render_crop_preview()

    def _render_crop_preview(self):
        if not self.preview_img_path or not os.path.isfile(self.preview_img_path):
            return
        try:
            orig = Image.open(self.preview_img_path).convert("RGB")
            cropped = auto_crop_white_margins(
                orig,
                self.var_crop_enable.get(),
                self.var_threshold.get(),
                0.015,
                self.var_padding.get(),
                self.var_max_crop.get() / 100.0,
            )

            rel = os.path.join(os.path.basename(os.path.dirname(self.preview_img_path)), os.path.basename(self.preview_img_path))
            self.lbl_preview_file.config(text=f"当前抽样：{rel}")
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
        win.geometry("680x560")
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

    def pick_src_dir(self):
        d = filedialog.askdirectory(title="选择包含 0001、0010 等章节文件夹的漫画卷目录")
        if d:
            self.var_src.set(d)
            for ext in ("png", "jpg", "jpeg", "webp", "bmp"):
                p = os.path.join(d, f"icon.{ext}")
                if os.path.isfile(p):
                    self.var_icon.set(p)
                    break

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
        src = self.var_src.get().strip()
        out_dir = self.var_out_dir.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("提示", "请先选择有效的漫画卷文件夹！")
            return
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

        threading.Thread(target=self._worker, args=(src, out_dir, dev, tpl_path), daemon=True).start()

    def _worker(self, src, out_dir, dev, tpl_path):
        try:
            scale = 4 if dev == "dsi" else 3
            full_w, full_h = 256 * scale, 192 * scale

            chapters = sorted(
                d for d in os.listdir(src)
                if os.path.isdir(os.path.join(src, d)) and len(d) == 4 and d.isdigit()
            )
            if not chapters:
                raise RuntimeError("该文件夹下没有找到 4 位数字命名的章节文件夹（例如 0001、0010）！\n可点击右上角“使用帮助”查看文件夹建立规则。")

            chap_imgs = []
            total_pages = 0
            for chap in chapters:
                cdir = os.path.join(src, chap)
                imgs = []
                for ext in EXTS:
                    imgs.extend(glob.glob(os.path.join(cdir, ext)))
                    imgs.extend(glob.glob(os.path.join(cdir, ext.upper())))
                imgs = sorted(set(imgs), key=natural_sort_key)
                if imgs:
                    chap_imgs.append((chap, imgs))
                    total_pages += len(imgs)

            if total_pages == 0:
                raise RuntimeError("章节文件夹里没有找到任何图片！")

            self.set_progress(0, total_pages + 1)
            self.log(f"共检测到 {len(chap_imgs)} 个章节，总计 {total_pages} 页，开始转码...")

            enable_crop = self.var_crop_enable.get()
            threshold = self.var_threshold.get()
            max_ratio = self.var_max_crop.get() / 100.0
            padding = self.var_padding.get()

            chapters_data = []
            done = 0
            for chap, imgs in chap_imgs:
                files = []
                for idx, p in enumerate(imgs, start=1):
                    img = Image.open(p).convert("RGB")
                    img = auto_crop_white_margins(img, enable_crop, threshold, 0.015, padding, max_ratio)
                    img = img.transpose(Image.Transpose.ROTATE_270)
                    files.append((f"page{idx:03d}_thumb.bin", img_to_rgb555_bytes(img, 256, 192)))
                    files.append((f"page{idx:03d}_mid.bin", img_to_rgb555_bytes(img, 512, 384)))
                    files.append((f"page{idx:03d}_full.bin", img_to_rgb555_bytes(img, full_w, full_h)))
                    done += 1
                    self.set_progress(done)
                chapters_data.append((chap, files))
                self.log(f"[转码完成] 章节 {chap}：{len(imgs)} 页")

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

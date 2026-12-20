import glob
import os
import re
import struct
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import numpy as np
from PIL import Image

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
    "SELECT 键": 1 << 2,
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
• 输出保存位置：生成后的 .nds 文件存放路径（默认保存在本软件所在目录）。
• 封面图标(可选)：显示在烧录卡或 TWiLight Menu++ 列表中的 32×32 小图标。
• 输出文件名：最终生成的 ROM 文件名，软件会自动补全 .nds 后缀，非法符号会自动替换为下划线。
• NDS菜单标题：在掌机游戏列表里显示的标题（支持中文和英文）。
  - 使用斜杠 / 换行，最多支持 3 行。
  - 示例：输入“妖精的旋律/Vol.01”在掌机里会分两行显示。
• 目标机型（请务必按实际掌机选择）：
  - DSi / DSi LL（1024×768 超清）：利用 16MB 内存，最高支持 4.0 倍高清放大。注意：不可在 NDSL 上运行！
  - NDSL / 饭盒（768×576 高清）：适配 4MB 内存，最高支持 3.0 倍高清放大（DSi 也可兼容运行）。


【2. 自动切白边设置】

扫描版漫画四周常有宽白边，开启后可自动裁掉白边，让漫画画面与对白文字在掌机屏幕上明显变大。

• 开启自动裁切漫画白边：勾选即开启，取消勾选则保留原图四周白边。
• 白色阈值（默认 220，范围 180~250）：
  - 亮度低于该数值的像素才被判定为漫画墨迹。
  - 如果老漫画扫描纸底发灰、白边切不干净，可适当调低（如 200）。
  - 如果漫画淡色网点较多担心误切，可适当调高（如 235）。
• 单边最大裁切%（默认 20%，范围 5~35%）：
  - 安全护栏：遇到整页大面积留白、只有中间一行字的页面时，最多每边只切掉设定比例，避免画面过度放大变形。
• 安全留白（默认 4 像素，范围 0~20）：
  - 扫描到漫画边框线后，向外多保留的缓冲像素，防止线条紧贴屏幕边缘。


【3. 掌机按键自定义】

可根据个人握持习惯，通过下拉菜单自由指定 6 个操作的按键：
• 放大画面：提高放大倍率，右屏黑框变小（适合看极小字迹）。
• 缩小画面：降低放大倍率，右屏黑框变大（一次看更大范围）。
• 下一页 / 上一页：在当前章节内翻页。
• 下一话 / 上一话：快速切换章节文件夹。
※ 建议 6 个功能不要设为同一个按键，以免操作冲突。"""
    ),
    (
        "3. 掌机操作指南",
        """【掌机握持与阅读方式】

1. 握持姿势
将 NDS / DSi 像看实体书一样【逆时针旋转 90° 竖着拿】：
• 右屏（下屏/触控屏）：显示当前页整页缩略图，同时作为触控放大区。
• 左屏（上屏）：平时显示“下一页”预览；当触控笔按住右屏时，实时显示高清放大画面。

2. 触控高清放大
• 用触控笔点按或拖动右屏任意位置，左屏会同步放大该区域。
• 右屏会显示一个黑色定位框，标示当前左屏正在放大的范围。
• 程序内置了触控防抖死区：笔尖按住不动时画面稳固不抖动，拖动时依然跟手。
• 松开触控笔后稍等片刻，左屏会自动恢复显示下一页预览。

3. 实时调整放大框大小
• 用触控笔按住右屏不放的同时，按你设定的【放大画面】或【缩小画面】按键（默认方向键右/左），即可实时看到黑框缩放，切换 4 档清晰度：
  - DSi 模式：1.5x / 2.0x / 3.0x / 4.0x
  - NDSL 模式：1.5x / 2.0x / 2.5x / 3.0x
• 2.0x 及以下自动调用 512×384 中清底图，搭配抗锯齿算法，线条细腻无锯齿。

4. 放进掌机运行
把生成的 .nds 文件直接复制到烧录卡或 DSi SD 卡的任意目录（如 roms/nds/），在菜单里像启动普通游戏一样打开即可。"""
    ),
    (
        "4. 常见问题",
        """Q1：点击生成时提示“没有找到 4 位数字命名的章节文件夹”？
A：请检查你选择的路径是否正确。应该选择“卷文件夹”本身，它的下一级必须直接是 0001、0002 或 0010、0020 这样的 4 位纯数字文件夹，不要多套一层，也不要直接选到 0001 里面去。

Q2：在 NDSL 上打开黑屏、白屏或报错？
A：请确认打包时“目标机型”是否误选了 DSi。DSi 版需要 16MB 内存，在只有 4MB 内存的 NDSL/初版 NDS 上无法运行，重新选“NDSL / 饭盒”生成即可。

Q3：单卷放多少页比较合适？
A：建议按实体漫画单行本分卷制作，每卷 150~250 页左右（DSi 版成品约 120~200 MB，NDSL 版约 80~140 MB）。不建议把十几卷塞进同一个 .nds，文件过大可能导致部分老烧录卡读取变慢或超出限制。

Q4：生成的漫画在掌机菜单里没有显示中文标题或图标？
A：部分较老的烧录卡内核不支持显示中文 Banner 标题（会显示乱码或空白），此时可在“NDS菜单标题”中改用英文或拼音；TWiLight Menu++ 均完美支持中文与自定义图标。

Q5：某些页面四周还是有一点黑边，正常吗？
A：正常。NDS 单屏比例固定为 4:3，而漫画单页通常偏修长，切掉白边后为了保证漫画人物不被拉扁变形，程序会按原比例等比缩放并在剩余极窄区域补黑边。"""
    ),
]


def get_app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def get_template_path(tpl_name: str) -> str:
    # 优先查找软件同级目录的 templates（方便以后手动更新模板）
    ext_path = os.path.join(get_app_dir(), "templates", tpl_name)
    if os.path.isfile(ext_path):
        return ext_path
    # 其次使用打包进 EXE 内部的内置模板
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
        self.root.geometry("700x730")
        self.root.resizable(False, False)

        self.app_dir = get_app_dir()
        self.help_win = None
        self.build_ui()

    def build_ui(self):
        pad = {"padx": 10, "pady": 5}

        # 顶部快捷栏（带醒目的使用帮助按钮）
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

        ttk.Label(f_crop, text="白色阈值(180~250)：").grid(row=1, column=0, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=180, to=250, textvariable=self.var_threshold, width=6).grid(row=1, column=1, sticky="w")

        ttk.Label(f_crop, text="单边最大裁切(%)：").grid(row=1, column=2, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=5, to=35, textvariable=self.var_max_crop, width=6).grid(row=1, column=3, sticky="w")

        ttk.Label(f_crop, text="安全留白(像素)：").grid(row=1, column=4, sticky="e", padx=5, pady=4)
        ttk.Spinbox(f_crop, from_=0, to=20, textvariable=self.var_padding, width=6).grid(row=1, column=5, sticky="w")

        # 3. 按键自定义
        f_keys = ttk.LabelFrame(self.root, text="3. 掌机按键自定义")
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

        # 检查是否有重复按键设置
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

#include <nds.h>
#include <fat.h>
#include <stdio.h>
#include <string.h>
#include <filesystem.h>
#include <dirent.h>
#include <sys/stat.h>
#include <stdlib.h>
#include <ctype.h>

// ================= 触控与平移设置 =================
#define TOUCH_DEADZONE   3
#define OSD_SHOW_FRAMES  75
static int pan_speeds[3] = {3, 6, 9}; // 慢 / 中 / 快（可通过 keys.cfg 覆盖）
static int current_pan_idx = 1;       // 默认中速
static const char* PAN_LABELS[3] = {"SLOW", "MID", "FAST"};
// ================================================

static u32 btn_zoom_in      = KEY_RIGHT;
static u32 btn_zoom_out     = KEY_LEFT;
static u32 btn_next_page    = KEY_UP;
static u32 btn_prev_page    = KEY_DOWN;
static u32 btn_next_chapter = KEY_L;
static u32 btn_prev_chapter = KEY_R;
static unsigned int rom_save_id = 0;

#if defined(__has_include)
  #if __has_include("resolution_config.h")
    #include "resolution_config.h"
  #endif
#endif
#ifndef FULL_SCALE
  #define FULL_SCALE 3
#endif

#define THUMB_W          256
#define THUMB_H          192
#define MID_SCALE        2
#define MID_W            (THUMB_W * MID_SCALE)
#define MID_H            (THUMB_H * MID_SCALE)
#define FULL_W           (THUMB_W * FULL_SCALE)
#define FULL_H           (THUMB_H * FULL_SCALE)
#define CROP_W           256
#define CROP_H           192

#define THUMB_SIZE       (THUMB_W * THUMB_H * 2)
#define MID_SIZE         (MID_W * MID_H * 2)
#define FULL_SIZE        (FULL_W * FULL_H * 2)
#define DEBOUNCE_FRAMES  12

static u16 thumb_buffer[THUMB_W * THUMB_H] __attribute__((aligned(4)));
static u16 next_thumb_buffer[THUMB_W * THUMB_H] __attribute__((aligned(4)));
static u16 mid_res_buffer[MID_W * MID_H] __attribute__((aligned(4)));
static u16 high_res_buffer[FULL_W * FULL_H] __attribute__((aligned(4)));
static u16 zoom_buffer[CROP_W * CROP_H] __attribute__((aligned(4)));

#if FULL_SCALE >= 4
static const float ZOOM_LEVELS[] = {1.5f, 2.0f, 2.5f, 3.0f, 4.0f};
#else
static const float ZOOM_LEVELS[] = {1.5f, 2.0f, 2.5f, 3.0f};
#endif
static const int NUM_ZOOM_LEVELS = sizeof(ZOOM_LEVELS) / sizeof(ZOOM_LEVELS[0]);
static int current_zoom_idx = NUM_ZOOM_LEVELS - 1;

static int valid_chapters[256];
static int total_chapters = 0;
static int current_chapter_idx = 0;

static bool fat_ready = false;
static char save_file_path[512] = "mangaman.pos";

static int osd_timer = 0;
static char osd_text[24] = "";

// ================= 文件读取与断点续读 =================
// 返回值: 0=文件不存在, 1=短读/损坏(已补零), 2=完整读取
static int read_bin_file(const char* path, u16* dst, size_t expected_bytes, bool zero_on_missing) {
    FILE* f = fopen(path, "rb");
    if (!f) {
        if (zero_on_missing) dmaFillWords(0, dst, expected_bytes);
        return 0;
    }
    size_t n = fread(dst, 1, expected_bytes, f);
    fclose(f);
    if (n < expected_bytes) {
        memset(((u8*)dst) + n, 0, expected_bytes - n);
        return 1;
    }
    return 2;
}

static bool is_file_exist(int chapter, int page, const char* suffix) {
    char file_path[64];
    snprintf(file_path, sizeof(file_path), "nitro:/%04d/page%03d_%s.bin", chapter, page, suffix);
    FILE* file = fopen(file_path, "rb");
    if (file) {
        fclose(file);
        return true;
    }
    return false;
}

static void init_save_path(int argc, char** argv) {
    if (argc > 0 && argv && argv[0] && argv[0][0] != '\0') {
        size_t len = strlen(argv[0]);
        if (len >= 4 && strcmp(argv[0] + len - 4, ".pos") == 0) {
            int n = snprintf(save_file_path, sizeof(save_file_path), "%s", argv[0]);
            if (n >= 0 && (size_t)n < sizeof(save_file_path)) return;
        } else {
            int n = snprintf(save_file_path, sizeof(save_file_path), "%s.pos", argv[0]);
            if (n >= 0 && (size_t)n < sizeof(save_file_path)) return;
        }
    }
    if (rom_save_id != 0) {
        snprintf(save_file_path, sizeof(save_file_path), "manga_%08X.pos", rom_save_id);
    } else {
        snprintf(save_file_path, sizeof(save_file_path), "mangaman.pos");
    }
}

static void save_progress(int chapter_num, int page) {
    if (!fat_ready) return;
    FILE* f = fopen(save_file_path, "w");
    if (f) {
        fprintf(f, "%d %d\n", chapter_num, page);
        fclose(f);
    }
}

static void load_progress(int* out_chap_idx, int* out_page) {
    if (!fat_ready) return;
    FILE* f = fopen(save_file_path, "r");
    if (!f) return;
    int saved_chap = 0, saved_page = 1;
    if (fscanf(f, "%d %d", &saved_chap, &saved_page) == 2) {
        for (int i = 0; i < total_chapters; i++) {
            if (valid_chapters[i] == saved_chap) {
                if (saved_page >= 1 && is_file_exist(saved_chap, saved_page, "thumb")) {
                    *out_chap_idx = i;
                    *out_page = saved_page;
                }
                break;
            }
        }
    }
    fclose(f);
}
// ===================================================

// ================= 竖屏正向迷你 5x7 字体绘制 =================
static void get_glyph_5x7(char c, uint8_t out[7]) {
    memset(out, 0, 7);
    static const uint8_t digits[10][7] = {
        {0x0E,0x11,0x13,0x15,0x19,0x11,0x0E}, // 0
        {0x04,0x0C,0x04,0x04,0x04,0x04,0x0E}, // 1
        {0x0E,0x11,0x01,0x02,0x04,0x08,0x1F}, // 2
        {0x1F,0x02,0x04,0x02,0x01,0x11,0x0E}, // 3
        {0x02,0x06,0x0A,0x12,0x1F,0x02,0x02}, // 4
        {0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E}, // 5
        {0x06,0x08,0x10,0x1E,0x11,0x11,0x0E}, // 6
        {0x1F,0x01,0x02,0x04,0x08,0x08,0x08}, // 7
        {0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E}, // 8
        {0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C}, // 9
    };
    static const uint8_t letters[26][7] = {
        {0x0E,0x11,0x11,0x1F,0x11,0x11,0x11}, // A
        {0x1E,0x11,0x11,0x1E,0x11,0x11,0x1E}, // B
        {0x0E,0x11,0x10,0x10,0x10,0x11,0x0E}, // C
        {0x1C,0x12,0x11,0x11,0x11,0x12,0x1C}, // D
        {0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F}, // E
        {0x1F,0x10,0x10,0x1E,0x10,0x10,0x10}, // F
        {0x0E,0x11,0x10,0x17,0x11,0x11,0x0F}, // G
        {0x11,0x11,0x11,0x1F,0x11,0x11,0x11}, // H
        {0x0E,0x04,0x04,0x04,0x04,0x04,0x0E}, // I
        {0x07,0x02,0x02,0x02,0x02,0x12,0x0C}, // J
        {0x11,0x12,0x14,0x18,0x14,0x12,0x11}, // K
        {0x10,0x10,0x10,0x10,0x10,0x10,0x1F}, // L
        {0x11,0x1B,0x15,0x15,0x11,0x11,0x11}, // M
        {0x11,0x19,0x15,0x13,0x11,0x11,0x11}, // N
        {0x0E,0x11,0x11,0x11,0x11,0x11,0x0E}, // O
        {0x1E,0x11,0x11,0x1E,0x10,0x10,0x10}, // P
        {0x0E,0x11,0x11,0x11,0x15,0x12,0x0D}, // Q
        {0x1E,0x11,0x11,0x1E,0x14,0x12,0x11}, // R
        {0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E}, // S
        {0x1F,0x04,0x04,0x04,0x04,0x04,0x04}, // T
        {0x11,0x11,0x11,0x11,0x11,0x11,0x0E}, // U
        {0x11,0x11,0x11,0x11,0x11,0x0A,0x04}, // V
        {0x11,0x11,0x11,0x15,0x15,0x1B,0x11}, // W
        {0x11,0x11,0x0A,0x04,0x0A,0x11,0x11}, // X
        {0x11,0x11,0x0A,0x04,0x04,0x04,0x04}, // Y
        {0x1F,0x01,0x02,0x04,0x08,0x10,0x1F}, // Z
    };
    if (c >= '0' && c <= '9') { memcpy(out, digits[c - '0'], 7); return; }
    if (c >= 'a' && c <= 'z') c -= 32;
    if (c >= 'A' && c <= 'Z') { memcpy(out, letters[c - 'A'], 7); return; }
    if (c == ':') { uint8_t g[7]={0x00,0x04,0x04,0x00,0x04,0x04,0x00}; memcpy(out,g,7); }
    else if (c == '.') { uint8_t g[7]={0x00,0x00,0x00,0x00,0x00,0x0C,0x0C}; memcpy(out,g,7); }
    else if (c == '/') { uint8_t g[7]={0x01,0x01,0x02,0x04,0x08,0x10,0x10}; memcpy(out,g,7); }
    else if (c == '-') { uint8_t g[7]={0x00,0x00,0x00,0x1F,0x00,0x00,0x00}; memcpy(out,g,7); }
    else if (c == '+') { uint8_t g[7]={0x00,0x04,0x04,0x1F,0x04,0x04,0x00}; memcpy(out,g,7); }
    else if (c == '(') { uint8_t g[7]={0x02,0x04,0x08,0x08,0x08,0x04,0x02}; memcpy(out,g,7); }
    else if (c == ')') { uint8_t g[7]={0x08,0x04,0x02,0x02,0x02,0x04,0x08}; memcpy(out,g,7); }
}

static inline void draw_px_portrait(u16* buf, int px, int py, u16 color) {
    if (px < 0 || px >= 192 || py < 0 || py >= 256) return;
    int nds_x = 255 - py;
    int nds_y = px;
    buf[nds_y * THUMB_W + nds_x] = color;
}

static void fill_rect_portrait(u16* buf, int x, int y, int w, int h, u16 color) {
    for (int j = y; j < y + h; j++) {
        for (int i = x; i < x + w; i++) {
            draw_px_portrait(buf, i, j, color);
        }
    }
}

static void draw_text_portrait(u16* buf, int x, int y, const char* s, u16 color, int scale) {
    uint8_t glyph[7];
    int cx = x;
    while (*s) {
        get_glyph_5x7(*s, glyph);
        for (int row = 0; row < 7; row++) {
            for (int col = 0; col < 5; col++) {
                if (glyph[row] & (1 << (4 - col))) {
                    for (int sy = 0; sy < scale; sy++) {
                        for (int sx = 0; sx < scale; sx++) {
                            draw_px_portrait(buf, cx + col * scale + sx, y + row * scale + sy, color);
                        }
                    }
                }
            }
        }
        cx += 6 * scale;
        s++;
    }
}

static void show_osd(const char* msg) {
    snprintf(osd_text, sizeof(osd_text), "%s", msg);
    osd_timer = OSD_SHOW_FRAMES;
}

static void draw_osd_on_buf(u16* buf) {
    if (osd_timer <= 0 || osd_text[0] == '\0') return;
    int len = (int)strlen(osd_text);
    int box_w = len * 6 + 7;
    int box_h = 13;
    if (box_w > 180) box_w = 180;
    u16 border = RGB15(24, 24, 28) | BIT(15);
    u16 bg     = RGB15(2, 3, 6) | BIT(15);
    u16 yellow = RGB15(31, 29, 10) | BIT(15);
    fill_rect_portrait(buf, 5, 5, box_w, box_h, border);
    fill_rect_portrait(buf, 6, 6, box_w - 2, box_h - 2, bg);
    draw_text_portrait(buf, 9, 8, osd_text, yellow, 1);
}

static void push_top_with_optional_osd(u16* src_buf, int bg_top) {
    if (osd_timer > 0 && osd_text[0] != '\0') {
        draw_osd_on_buf(src_buf);
    }
    DC_FlushRange(src_buf, THUMB_SIZE);
    dmaCopy(src_buf, bgGetGfxPtr(bg_top), THUMB_SIZE);
}

static void show_next_preview_top(int bg_top) {
    if (osd_timer > 0 && osd_text[0] != '\0') {
        memcpy(zoom_buffer, next_thumb_buffer, THUMB_SIZE);
        push_top_with_optional_osd(zoom_buffer, bg_top);
    } else {
        DC_FlushRange(next_thumb_buffer, THUMB_SIZE);
        dmaCopy(next_thumb_buffer, bgGetGfxPtr(bg_top), THUMB_SIZE);
    }
}
// =============================================================

void load_key_config() {
    FILE* f = fopen("nitro:/keys.cfg", "r");
    if (!f) return;
    unsigned int k1, k2, k3, k4, k5, k6;
    int p_slow = 3, p_mid = 6, p_fast = 9, def_zoom = -1;
    unsigned int parsed_rom_id = 0;
    int n = fscanf(f, "%u %u %u %u %u %u %d %d %d %d %x",
                   &k1, &k2, &k3, &k4, &k5, &k6,
                   &p_slow, &p_mid, &p_fast, &def_zoom, &parsed_rom_id);
    if (n >= 6) {
        btn_zoom_in      = k1;
        btn_zoom_out     = k2;
        btn_next_page    = k3;
        btn_prev_page    = k4;
        btn_next_chapter = k5;
        btn_prev_chapter = k6;
    }
    if (n >= 9) {
        if (p_slow >= 1 && p_slow <= 30) pan_speeds[0] = p_slow;
        if (p_mid  >= 1 && p_mid  <= 30) pan_speeds[1] = p_mid;
        if (p_fast >= 1 && p_fast <= 30) pan_speeds[2] = p_fast;
    }
    if (n >= 10 && def_zoom >= 0) {
        if (def_zoom >= NUM_ZOOM_LEVELS) def_zoom = NUM_ZOOM_LEVELS - 1;
        current_zoom_idx = def_zoom;
    }
    if (n >= 11 && parsed_rom_id != 0) {
        rom_save_id = parsed_rom_id;
    }
    fclose(f);
}

void scan_and_sort_chapters() {
    DIR* dir = opendir("nitro:/");
    if (!dir) return;

    struct dirent* entry;
    total_chapters = 0;

    while ((entry = readdir(dir))) {
        const char* name = entry->d_name;
        if (strlen(name) == 4 &&
            isdigit((unsigned char)name[0]) &&
            isdigit((unsigned char)name[1]) &&
            isdigit((unsigned char)name[2]) &&
            isdigit((unsigned char)name[3])) {

            bool is_dir = (entry->d_type == DT_DIR);
            if (entry->d_type == DT_UNKNOWN) {
                char full_path[64];
                snprintf(full_path, sizeof(full_path), "nitro:/%s", name);
                struct stat st;
                if (stat(full_path, &st) == 0 && S_ISDIR(st.st_mode)) {
                    is_dir = true;
                }
            }
            if (is_dir) {
                valid_chapters[total_chapters++] = atoi(name);
                if (total_chapters >= 256) break;
            }
        }
    }
    closedir(dir);

    for (int i = 0; i < total_chapters - 1; i++) {
        for (int j = 0; j < total_chapters - i - 1; j++) {
            if (valid_chapters[j] > valid_chapters[j + 1]) {
                int temp = valid_chapters[j];
                valid_chapters[j] = valid_chapters[j + 1];
                valid_chapters[j + 1] = temp;
            }
        }
    }
}

int count_chapter_pages(int chapter) {
    if (!is_file_exist(chapter, 1, "thumb")) return 1;
    int lo = 1, hi = 999;
    while (lo < hi) {
        int mid = (lo + hi + 1) / 2;
        if (is_file_exist(chapter, mid, "thumb")) lo = mid;
        else hi = mid - 1;
    }
    return lo;
}

void draw_jump_menu(int bg_top, int sel_chap_idx, int sel_page, int max_pages) {
    memcpy(zoom_buffer, next_thumb_buffer, THUMB_SIZE);

    u16 bg_col     = RGB15(3, 4, 7) | BIT(15);
    u16 border_col = RGB15(26, 26, 30) | BIT(15);
    u16 white      = RGB15(31, 31, 31) | BIT(15);
    u16 yellow     = RGB15(31, 29, 10) | BIT(15);
    u16 cyan       = RGB15(14, 28, 31) | BIT(15);

    fill_rect_portrait(zoom_buffer, 10, 42, 172, 172, border_col);
    fill_rect_portrait(zoom_buffer, 12, 44, 168, 168, bg_col);

    draw_text_portrait(zoom_buffer, 42, 54, "JUMP MENU", yellow, 2);
    fill_rect_portrait(zoom_buffer, 20, 74, 152, 1, border_col);

    char line[32];
    snprintf(line, sizeof(line), "CH: %04d (%d/%d)", valid_chapters[sel_chap_idx], sel_chap_idx + 1, total_chapters);
    draw_text_portrait(zoom_buffer, 22, 86, line, cyan, 1);

    snprintf(line, sizeof(line), "PG: %03d / %03d", sel_page, max_pages);
    draw_text_portrait(zoom_buffer, 22, 104, line, white, 2);

    fill_rect_portrait(zoom_buffer, 20, 128, 152, 1, border_col);

    draw_text_portrait(zoom_buffer, 22, 138, "UP/DOWN   : +/-1 PG", white, 1);
    draw_text_portrait(zoom_buffer, 22, 152, "LEFT/RIGHT: +/-10 PG", white, 1);
    draw_text_portrait(zoom_buffer, 22, 166, "L / R     : PREV/NEXT", white, 1);
    draw_text_portrait(zoom_buffer, 22, 186, "A: GO   B/SEL: BACK", yellow, 1);

    DC_FlushRange(zoom_buffer, THUMB_SIZE);
    dmaCopy(zoom_buffer, bgGetGfxPtr(bg_top), THUMB_SIZE);
}

static inline u32 unpack_rgb555(u16 p) {
    return ((u32)p | ((u32)p << 16)) & 0x03E07C1F;
}

static void clamp_center_to_zoom(int* tx, int* ty) {
    float multiplier = ZOOM_LEVELS[current_zoom_idx];
    int rw = (int)(256.0f / multiplier);
    int rh = (rw * 3) / 4;
    int half_w = rw / 2;
    int half_h = rh / 2;

    if (*tx < half_w) *tx = half_w;
    if (*tx > THUMB_W - half_w) *tx = THUMB_W - half_w;
    if (*ty < half_h) *ty = half_h;
    if (*ty > THUMB_H - half_h) *ty = THUMB_H - half_h;
}

void update_hd_crop_scaled(int center_x, int center_y, int bg_top) {
    float multiplier = ZOOM_LEVELS[current_zoom_idx];

    bool use_mid = (multiplier <= 2.01f);
    u16* src_buf = use_mid ? mid_res_buffer : high_res_buffer;
    int src_w = use_mid ? MID_W : FULL_W;
    int src_h = use_mid ? MID_H : FULL_H;
    int src_scale = use_mid ? MID_SCALE : FULL_SCALE;

    int crop_w = (int)((float)src_w / multiplier);
    int crop_h = (crop_w * 3) / 4;

    int hd_cx = center_x * src_scale;
    int hd_cy = center_y * src_scale;

    int start_x = hd_cx - (crop_w / 2);
    int start_y = hd_cy - (crop_h / 2);

    if (start_x < 0) start_x = 0;
    if (start_x > (src_w - crop_w)) start_x = src_w - crop_w;
    if (start_y < 0) start_y = 0;
    if (start_y > (src_h - crop_h)) start_y = src_h - crop_h;

    if (crop_w == CROP_W && crop_h == CROP_H) {
        for (int y = 0; y < CROP_H; y++) {
            memcpy(&zoom_buffer[y * CROP_W], &src_buf[(start_y + y) * src_w + start_x], CROP_W * 2);
        }
    } else {
        uint32_t step_x = (crop_w << 16) / CROP_W;
        uint32_t step_y = (crop_h << 16) / CROP_H;

        uint32_t curr_y_fp = 0;
        for (int y = 0; y < CROP_H; y++) {
            int tex_y0 = start_y + (curr_y_fp >> 16);
            int tex_y1 = (tex_y0 + 1 < src_h) ? (tex_y0 + 1) : tex_y0;
            uint32_t wy = (curr_y_fp >> 12) & 15;
            uint32_t inv_wy = 16 - wy;

            u16* src_row0 = &src_buf[tex_y0 * src_w];
            u16* src_row1 = &src_buf[tex_y1 * src_w];
            u16* dst_row = &zoom_buffer[y * CROP_W];

            uint32_t curr_x_fp = 0;
            for (int x = 0; x < CROP_W; x++) {
                int tex_x0 = start_x + (curr_x_fp >> 16);
                int tex_x1 = (tex_x0 + 1 < src_w) ? (tex_x0 + 1) : tex_x0;
                uint32_t wx = (curr_x_fp >> 12) & 15;
                uint32_t inv_wx = 16 - wx;

                u32 c00 = unpack_rgb555(src_row0[tex_x0]);
                u32 c01 = unpack_rgb555(src_row0[tex_x1]);
                u32 c10 = unpack_rgb555(src_row1[tex_x0]);
                u32 c11 = unpack_rgb555(src_row1[tex_x1]);

                u32 top_c = ((c00 * inv_wx + c01 * wx) >> 4) & 0x03E07C1F;
                u32 bot_c = ((c10 * inv_wx + c11 * wx) >> 4) & 0x03E07C1F;
                u32 fin_c = ((top_c * inv_wy + bot_c * wy) >> 4) & 0x03E07C1F;

                dst_row[x] = (u16)(fin_c | (fin_c >> 16)) | BIT(15);
                curr_x_fp += step_x;
            }
            curr_y_fp += step_y;
        }
    }

    push_top_with_optional_osd(zoom_buffer, bg_top);
}

void load_comic_page_double_view(int chap_idx, int page, int bg_top, int bg_bottom) {
    char path[64];
    int chapter = valid_chapters[chap_idx];

    snprintf(path, sizeof(path), "nitro:/%04d/page%03d_full.bin", chapter, page);
    read_bin_file(path, high_res_buffer, FULL_SIZE, true);

    snprintf(path, sizeof(path), "nitro:/%04d/page%03d_mid.bin", chapter, page);
    read_bin_file(path, mid_res_buffer, MID_SIZE, true);

    snprintf(path, sizeof(path), "nitro:/%04d/page%03d_thumb.bin", chapter, page);
    read_bin_file(path, thumb_buffer, THUMB_SIZE, true);

    // 直接尝试读取下一页缩略图，失败再尝试下一话第 1 页，省去重复 fopen 检查
    snprintf(path, sizeof(path), "nitro:/%04d/page%03d_thumb.bin", chapter, page + 1);
    if (read_bin_file(path, next_thumb_buffer, THUMB_SIZE, false) == 0) {
        int next_ret = 0;
        if (chap_idx < total_chapters - 1) {
            snprintf(path, sizeof(path), "nitro:/%04d/page001_thumb.bin", valid_chapters[chap_idx + 1]);
            next_ret = read_bin_file(path, next_thumb_buffer, THUMB_SIZE, false);
        }
        if (next_ret == 0) {
            dmaFillWords(0, next_thumb_buffer, THUMB_SIZE);
        }
    }

    show_next_preview_top(bg_top);

    DC_FlushRange(thumb_buffer, THUMB_SIZE);
    dmaCopy(thumb_buffer, bgGetGfxPtr(bg_bottom), THUMB_SIZE);
}

void draw_radar_rect_dynamic(u16* dst_buf, int tx, int ty) {
    float multiplier = ZOOM_LEVELS[current_zoom_idx];
    int rw = (int)(256.0f / multiplier);
    int rh = (rw * 3) / 4;
    if (rw < 2) rw = 2;
    if (rh < 2) rh = 2;

    int rx = tx - (rw / 2);
    int ry = ty - (rh / 2);

    if (rx < 0) rx = 0;
    if (rx > (THUMB_W - rw)) rx = THUMB_W - rw;
    if (ry < 0) ry = 0;
    if (ry > (THUMB_H - rh)) ry = THUMB_H - rh;

    u16 black = RGB15(0, 0, 0) | BIT(15);

    for (int x = rx; x < rx + rw; x++) {
        dst_buf[ry * THUMB_W + x] = black;
        dst_buf[(ry + rh - 1) * THUMB_W + x] = black;
    }
    for (int y = ry; y < ry + rh; y++) {
        dst_buf[y * THUMB_W + rx] = black;
        dst_buf[y * THUMB_W + (rx + rw - 1)] = black;
    }
}

static void render_zoom_and_radar(int tx, int ty, int bg_top, int bg_bottom) {
    update_hd_crop_scaled(tx, ty, bg_top);
    memcpy(zoom_buffer, thumb_buffer, THUMB_SIZE);
    draw_radar_rect_dynamic(zoom_buffer, tx, ty);
    DC_FlushRange(zoom_buffer, THUMB_SIZE);
    dmaCopy(zoom_buffer, bgGetGfxPtr(bg_bottom), THUMB_SIZE);
}

int main(int argc, char** argv) {
    fat_ready = fatInitDefault();

    if (!nitroFSInit(NULL)) {
        consoleDemoInit();
        perror("NitroFS initialization failed!");
        while(pmMainLoop()) swiWaitForVBlank();
        return 0;
    }

    load_key_config();
    init_save_path(argc, argv);
    scan_and_sort_chapters();

    if (total_chapters == 0) {
        consoleDemoInit();
        printf("Error: No valid 4-digit comic folders detected in NitroFS!");
        while(pmMainLoop()) swiWaitForVBlank();
        return 0;
    }

    lcdMainOnBottom();

    videoSetMode(MODE_5_2D);
    vramSetBankA(VRAM_A_MAIN_BG);
    int bg_touch_bottom = bgInit(3, BgType_Bmp16, BgSize_B16_256x256, 0, 0);

    videoSetModeSub(MODE_5_2D);
    vramSetBankC(VRAM_C_SUB_BG);
    int bg_view_top = bgInitSub(3, BgType_Bmp16, BgSize_B16_256x256, 0, 0);

    current_chapter_idx = 0;
    int current_page = 1;
    load_progress(&current_chapter_idx, &current_page);

    load_comic_page_double_view(current_chapter_idx, current_page, bg_view_top, bg_touch_bottom);

    touchPosition touch_pos;
    int last_tx = THUMB_W - 1;
    int last_ty = THUMB_H - 1;
    clamp_center_to_zoom(&last_tx, &last_ty);

    bool in_zoom_mode = false;
    bool lock_zoom_mode = false;
    int debounce_counter = 0;

    bool in_jump_menu = false;
    int jump_chap_idx = 0;
    int jump_page = 1;
    int jump_max_pages = 1;

    char msg_buf[24];

    while(pmMainLoop()) {
        scanKeys();
        u32 keys_down = keysDown();
        u32 keys_held = keysHeld();

        // 合盖熄屏与休眠处理
        if (keys_held & KEY_LID) {
            powerOff(PM_BACKLIGHT_TOP | PM_BACKLIGHT_BOTTOM);
            systemSleep();
            while (pmMainLoop() && (keysHeld() & KEY_LID)) {
                swiWaitForVBlank();
                scanKeys();
            }
            powerOn(PM_BACKLIGHT_TOP | PM_BACKLIGHT_BOTTOM);
            scanKeys();
            continue;
        }

        // OSD 自动倒计时并在到期时干净擦除角标
        if (osd_timer > 0 && !in_jump_menu) {
            osd_timer--;
            if (osd_timer == 0) {
                if (lock_zoom_mode || in_zoom_mode) {
                    update_hd_crop_scaled(last_tx, last_ty, bg_view_top);
                } else {
                    show_next_preview_top(bg_view_top);
                }
            }
        }

        // 章节页码跳转菜单
        if (in_jump_menu) {
            bool menu_dirty = false;
            if (keys_down & (KEY_B | KEY_SELECT)) {
                in_jump_menu = false;
                osd_timer = 0;
                if (lock_zoom_mode) {
                    render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
                } else {
                    show_next_preview_top(bg_view_top);
                }
            } else if (keys_down & KEY_A) {
                in_jump_menu = false;
                in_zoom_mode = false;
                osd_timer = 0;
                debounce_counter = 0;
                current_chapter_idx = jump_chap_idx;
                current_page = jump_page;
                load_comic_page_double_view(current_chapter_idx, current_page, bg_view_top, bg_touch_bottom);
                save_progress(valid_chapters[current_chapter_idx], current_page);
                if (lock_zoom_mode) {
                    last_tx = THUMB_W - 1;
                    last_ty = THUMB_H - 1;
                    clamp_center_to_zoom(&last_tx, &last_ty);
                    render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
                }
            } else if (keys_down & KEY_UP) {
                if (jump_page < jump_max_pages) { jump_page++; menu_dirty = true; }
            } else if (keys_down & KEY_DOWN) {
                if (jump_page > 1) { jump_page--; menu_dirty = true; }
            } else if (keys_down & KEY_RIGHT) {
                jump_page += 10;
                if (jump_page > jump_max_pages) jump_page = jump_max_pages;
                menu_dirty = true;
            } else if (keys_down & KEY_LEFT) {
                jump_page -= 10;
                if (jump_page < 1) jump_page = 1;
                menu_dirty = true;
            } else if (keys_down & KEY_R) {
                if (jump_chap_idx < total_chapters - 1) {
                    jump_chap_idx++;
                    jump_max_pages = count_chapter_pages(valid_chapters[jump_chap_idx]);
                    jump_page = 1;
                    menu_dirty = true;
                }
            } else if (keys_down & KEY_L) {
                if (jump_chap_idx > 0) {
                    jump_chap_idx--;
                    jump_max_pages = count_chapter_pages(valid_chapters[jump_chap_idx]);
                    jump_page = 1;
                    menu_dirty = true;
                }
            }

            if (menu_dirty) {
                draw_jump_menu(bg_view_top, jump_chap_idx, jump_page, jump_max_pages);
            }
            swiWaitForVBlank();
            continue;
        }

        // 按 SELECT 打开跳转菜单
        if (keys_down & KEY_SELECT) {
            in_jump_menu = true;
            in_zoom_mode = false;
            osd_timer = 0;
            debounce_counter = 0;
            jump_chap_idx = current_chapter_idx;
            jump_page = current_page;
            jump_max_pages = count_chapter_pages(valid_chapters[jump_chap_idx]);
            DC_FlushRange(thumb_buffer, THUMB_SIZE);
            dmaCopy(thumb_buffer, bgGetGfxPtr(bg_touch_bottom), THUMB_SIZE);
            draw_jump_menu(bg_view_top, jump_chap_idx, jump_page, jump_max_pages);
            swiWaitForVBlank();
            continue;
        }

        // 按 START 开关放大镜锁定模式
        if (keys_down & KEY_START) {
            lock_zoom_mode = !lock_zoom_mode;
            in_zoom_mode = false;
            osd_timer = 0;
            debounce_counter = 0;
            if (lock_zoom_mode) {
                show_osd("LOCK ON");
                clamp_center_to_zoom(&last_tx, &last_ty);
                render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
            } else {
                show_next_preview_top(bg_view_top);
                DC_FlushRange(thumb_buffer, THUMB_SIZE);
                dmaCopy(thumb_buffer, bgGetGfxPtr(bg_touch_bottom), THUMB_SIZE);
            }
            swiWaitForVBlank();
            continue;
        }

        bool page_changed = false;
        bool zoom_changed = false;

        if (lock_zoom_mode) {
            // ================= 锁定模式 =================
            // A/B 调缩放，X/Y 调移速，L 下一页 / R 上一页，十字键平滑平移
            bool pan_changed = false;

            if (keys_down & KEY_A) {
                if (current_zoom_idx < NUM_ZOOM_LEVELS - 1) {
                    current_zoom_idx++;
                    zoom_changed = true;
                }
                snprintf(msg_buf, sizeof(msg_buf), "Z:%.1fX", ZOOM_LEVELS[current_zoom_idx]);
                show_osd(msg_buf);
                pan_changed = true; // 确保即使到达上限也提示当前倍率
            } else if (keys_down & KEY_B) {
                if (current_zoom_idx > 0) {
                    current_zoom_idx--;
                    zoom_changed = true;
                }
                snprintf(msg_buf, sizeof(msg_buf), "Z:%.1fX", ZOOM_LEVELS[current_zoom_idx]);
                show_osd(msg_buf);
                pan_changed = true;
            }

            if (keys_down & KEY_X) {
                if (current_pan_idx < 2) {
                    current_pan_idx++;
                }
                snprintf(msg_buf, sizeof(msg_buf), "SPD:%s(%d)", PAN_LABELS[current_pan_idx], pan_speeds[current_pan_idx]);
                show_osd(msg_buf);
                pan_changed = true;
            } else if (keys_down & KEY_Y) {
                if (current_pan_idx > 0) {
                    current_pan_idx--;
                }
                snprintf(msg_buf, sizeof(msg_buf), "SPD:%s(%d)", PAN_LABELS[current_pan_idx], pan_speeds[current_pan_idx]);
                show_osd(msg_buf);
                pan_changed = true;
            }

            if (keys_down & KEY_L) {
                if (is_file_exist(valid_chapters[current_chapter_idx], current_page + 1, "thumb")) {
                    current_page++;
                    page_changed = true;
                } else if (current_chapter_idx < total_chapters - 1) {
                    current_chapter_idx++;
                    current_page = 1;
                    page_changed = true;
                }
            } else if (keys_down & KEY_R) {
                if (current_page > 1) {
                    current_page--;
                    page_changed = true;
                } else if (current_chapter_idx > 0) {
                    current_chapter_idx--;
                    current_page = count_chapter_pages(valid_chapters[current_chapter_idx]);
                    page_changed = true;
                }
            }

            if (page_changed) {
                osd_timer = 0;
                load_comic_page_double_view(current_chapter_idx, current_page, bg_view_top, bg_touch_bottom);
                save_progress(valid_chapters[current_chapter_idx], current_page);
                last_tx = THUMB_W - 1;
                last_ty = THUMB_H - 1;
                clamp_center_to_zoom(&last_tx, &last_ty);
                render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
            } else {
                bool need_redraw = zoom_changed || pan_changed;
                int old_tx = last_tx, old_ty = last_ty;
                int pan_step = pan_speeds[current_pan_idx];

                if (keys_held & KEY_RIGHT) last_tx += pan_step;
                if (keys_held & KEY_LEFT)  last_tx -= pan_step;
                if (keys_held & KEY_UP)    last_ty -= pan_step;
                if (keys_held & KEY_DOWN)  last_ty += pan_step;

                if (keys_held & KEY_TOUCH) {
                    touchRead(&touch_pos);
                    if (touch_pos.px > 0 || touch_pos.py > 0) {
                        if (abs(touch_pos.px - last_tx) >= TOUCH_DEADZONE ||
                            abs(touch_pos.py - last_ty) >= TOUCH_DEADZONE) {
                            last_tx = touch_pos.px;
                            last_ty = touch_pos.py;
                        }
                    }
                }

                clamp_center_to_zoom(&last_tx, &last_ty);
                if (last_tx != old_tx || last_ty != old_ty) {
                    need_redraw = true;
                }

                if (need_redraw) {
                    render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
                }
            }
        } else {
            // ================= 常规触控模式 =================
            if (keys_down & btn_zoom_in) {
                if (current_zoom_idx < NUM_ZOOM_LEVELS - 1) {
                    current_zoom_idx++;
                    zoom_changed = true;
                }
                snprintf(msg_buf, sizeof(msg_buf), "Z:%.1fX", ZOOM_LEVELS[current_zoom_idx]);
                show_osd(msg_buf);
                if (!in_zoom_mode) {
                    show_next_preview_top(bg_view_top);
                }
            }
            else if (keys_down & btn_zoom_out) {
                if (current_zoom_idx > 0) {
                    current_zoom_idx--;
                    zoom_changed = true;
                }
                snprintf(msg_buf, sizeof(msg_buf), "Z:%.1fX", ZOOM_LEVELS[current_zoom_idx]);
                show_osd(msg_buf);
                if (!in_zoom_mode) {
                    show_next_preview_top(bg_view_top);
                }
            }

            if (keys_down & btn_next_chapter) {
                if (current_chapter_idx < total_chapters - 1) {
                    current_chapter_idx++;
                    current_page = 1;
                    page_changed = true;
                }
            }
            else if (keys_down & btn_prev_chapter) {
                if (current_chapter_idx > 0) {
                    current_chapter_idx--;
                    current_page = 1;
                    page_changed = true;
                }
            }
            else if (keys_down & btn_next_page) {
                if (is_file_exist(valid_chapters[current_chapter_idx], current_page + 1, "thumb")) {
                    current_page++;
                    page_changed = true;
                } else if (current_chapter_idx < total_chapters - 1) {
                    current_chapter_idx++;
                    current_page = 1;
                    page_changed = true;
                }
            }
            else if (keys_down & btn_prev_page) {
                if (current_page > 1) {
                    current_page--;
                    page_changed = true;
                } else if (current_chapter_idx > 0) {
                    current_chapter_idx--;
                    current_page = count_chapter_pages(valid_chapters[current_chapter_idx]);
                    page_changed = true;
                }
            }

            if (page_changed) {
                in_zoom_mode = false;
                osd_timer = 0;
                debounce_counter = 0;
                load_comic_page_double_view(current_chapter_idx, current_page, bg_view_top, bg_touch_bottom);
                save_progress(valid_chapters[current_chapter_idx], current_page);
            }
            else {
                u16* bottom_vram = bgGetGfxPtr(bg_touch_bottom);

                if (keys_held & KEY_TOUCH) {
                    touchRead(&touch_pos);
                    if (touch_pos.px > 0 || touch_pos.py > 0) {
                        bool need_redraw = false;

                        if (!in_zoom_mode) {
                            last_tx = touch_pos.px;
                            last_ty = touch_pos.py;
                            in_zoom_mode = true;
                            need_redraw = true;
                        } else {
                            if (abs(touch_pos.px - last_tx) >= TOUCH_DEADZONE ||
                                abs(touch_pos.py - last_ty) >= TOUCH_DEADZONE) {
                                last_tx = touch_pos.px;
                                last_ty = touch_pos.py;
                                need_redraw = true;
                            }
                            if (zoom_changed || (keys_down & (btn_zoom_in | btn_zoom_out))) {
                                need_redraw = true;
                            }
                        }

                        debounce_counter = DEBOUNCE_FRAMES;

                        if (need_redraw) {
                            render_zoom_and_radar(last_tx, last_ty, bg_view_top, bg_touch_bottom);
                        }
                    }
                }
                else {
                    if (in_zoom_mode) {
                        debounce_counter--;

                        if (debounce_counter <= 0) {
                            in_zoom_mode = false;
                            show_next_preview_top(bg_view_top);

                            DC_FlushRange(thumb_buffer, THUMB_SIZE);
                            dmaCopy(thumb_buffer, bottom_vram, THUMB_SIZE);
                        }
                    }
                }
            }
        }

        swiWaitForVBlank();
    }
    return 0;
}

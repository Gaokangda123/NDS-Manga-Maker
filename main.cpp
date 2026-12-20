#include <nds.h>
#include <stdio.h>
#include <string.h>
#include <filesystem.h>
#include <dirent.h>
#include <stdlib.h>
#include <ctype.h>

// ================= 触控防抖设置 =================
// 防抖死区（像素）：笔尖移动小于该值时锁定画面不抖动
// 默认 3 像素最稳；如果觉得拖动不够灵敏可改 2，如果老机子屏幕老化抖得厉害可改 4
#define TOUCH_DEADZONE   3
// ================================================

// 默认按键（如果本地软件生成了 keys.cfg，启动时会自动覆盖为你的自定义按键）
static u32 btn_zoom_in      = KEY_RIGHT;
static u32 btn_zoom_out     = KEY_LEFT;
static u32 btn_next_page    = KEY_UP;
static u32 btn_prev_page    = KEY_DOWN;
static u32 btn_next_chapter = KEY_L;
static u32 btn_prev_chapter = KEY_R;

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
static const float ZOOM_LEVELS[] = {1.5f, 2.0f, 3.0f, 4.0f};
#else
static const float ZOOM_LEVELS[] = {1.5f, 2.0f, 2.5f, 3.0f};
#endif
static int current_zoom_idx = 3;

static int valid_chapters[256];
static int total_chapters = 0;
static int current_chapter_idx = 0;

void load_key_config() {
    FILE* f = fopen("nitro:/keys.cfg", "r");
    if (!f) return;
    unsigned int k1, k2, k3, k4, k5, k6;
    if (fscanf(f, "%u %u %u %u %u %u", &k1, &k2, &k3, &k4, &k5, &k6) == 6) {
        btn_zoom_in      = k1;
        btn_zoom_out     = k2;
        btn_next_page    = k3;
        btn_prev_page    = k4;
        btn_next_chapter = k5;
        btn_prev_chapter = k6;
    }
    fclose(f);
}

void scan_and_sort_chapters() {
    DIR* dir = opendir("nitro:/");
    if (!dir) return;
    
    struct dirent* entry;
    total_chapters = 0;
    
    while ((entry = readdir(dir))) {
        if (entry->d_type == DT_DIR) {
            char* name = entry->d_name;
            if (strlen(name) == 4 && isdigit(name[0]) && isdigit(name[1]) && isdigit(name[2]) && isdigit(name[3])) {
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

bool is_file_exist(int chapter, int page, const char* suffix) {
    char file_path[64];
    sprintf(file_path, "nitro:/%04d/page%03d_%s.bin", chapter, page, suffix);
    FILE* file = fopen(file_path, "rb");
    if (file) {
        fclose(file);
        return true;
    }
    return false;
}

static inline u32 unpack_rgb555(u16 p) {
    return ((u32)p | ((u32)p << 16)) & 0x03E07C1F;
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

    DC_FlushRange(zoom_buffer, THUMB_SIZE);
    dmaCopy(zoom_buffer, bgGetGfxPtr(bg_top), THUMB_SIZE);
}

void load_comic_page_double_view(int chapter, int page, int bg_top, int bg_bottom) {
    char path[64];

    sprintf(path, "nitro:/%04d/page%03d_full.bin", chapter, page);
    FILE* f_full = fopen(path, "rb");
    if (f_full) {
        fread(high_res_buffer, 1, FULL_SIZE, f_full);
        fclose(f_full);
    } else {
        dmaFillWords(0, high_res_buffer, FULL_SIZE);
    }

    sprintf(path, "nitro:/%04d/page%03d_mid.bin", chapter, page);
    FILE* f_mid = fopen(path, "rb");
    if (f_mid) {
        fread(mid_res_buffer, 1, MID_SIZE, f_mid);
        fclose(f_mid);
    } else {
        dmaFillWords(0, mid_res_buffer, MID_SIZE);
    }

    sprintf(path, "nitro:/%04d/page%03d_thumb.bin", chapter, page);
    FILE* f_thumb = fopen(path, "rb");
    if (f_thumb) {
        fread(thumb_buffer, 1, THUMB_SIZE, f_thumb);
        fclose(f_thumb);
    } else {
        dmaFillWords(0, thumb_buffer, THUMB_SIZE);
    }

    if (is_file_exist(chapter, page + 1, "thumb")) {
        sprintf(path, "nitro:/%04d/page%03d_thumb.bin", chapter, page + 1);
        FILE* f_next = fopen(path, "rb");
        if (f_next) {
            fread(next_thumb_buffer, 1, THUMB_SIZE, f_next);
            fclose(f_next);
        }
    } else {
        dmaFillWords(0, next_thumb_buffer, THUMB_SIZE); 
    }

    DC_FlushRange(next_thumb_buffer, THUMB_SIZE);
    dmaCopy(next_thumb_buffer, bgGetGfxPtr(bg_top), THUMB_SIZE);

    DC_FlushRange(thumb_buffer, THUMB_SIZE);
    dmaCopy(thumb_buffer, bgGetGfxPtr(bg_bottom), THUMB_SIZE);
}

void draw_radar_rect_dynamic(u16* dst_buf, int tx, int ty) {
    float multiplier = ZOOM_LEVELS[current_zoom_idx];
    int rw = (int)(256.0f / multiplier);
    int rh = (rw * 3) / 4; 
    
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

int main(void) {
    if (!nitroFSInit(NULL)) {
        consoleDemoInit();
        perror("NitroFS initialization failed!");
        while(1) swiWaitForVBlank();
    }

    load_key_config();
    scan_and_sort_chapters();
    
    if (total_chapters == 0) {
        consoleDemoInit();
        printf("Error: No valid 4-digit comic folders detected in NitroFS!");
        while(1) swiWaitForVBlank();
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

    load_comic_page_double_view(valid_chapters[current_chapter_idx], current_page, bg_view_top, bg_touch_bottom);

    touchPosition touch_pos;
    int last_tx = THUMB_W / 2;
    int last_ty = THUMB_H / 2;

    bool in_zoom_mode = false;
    int debounce_counter = 0;

    while(1) {
        scanKeys();
        u32 keys_down = keysDown();
        u32 keys_held = keysHeld();
        bool page_changed = false;
        bool zoom_changed = false;

        if (keys_down & btn_zoom_in) { 
            if (current_zoom_idx < 3) {
                current_zoom_idx++;
                zoom_changed = true;
            }
        }
        else if (keys_down & btn_zoom_out) { 
            if (current_zoom_idx > 0) {
                current_zoom_idx--;
                zoom_changed = true;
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
                current_page++; page_changed = true;
            }
        }
        else if (keys_down & btn_prev_page) {
            if (current_page > 1) {
                current_page--; page_changed = true;
            }
        }

        if (page_changed) {
            in_zoom_mode = false;
            debounce_counter = 0;
            load_comic_page_double_view(valid_chapters[current_chapter_idx], current_page, bg_view_top, bg_touch_bottom);
        }
        else {
            u16* bottom_vram = bgGetGfxPtr(bg_touch_bottom);
            
            if (keys_held & KEY_TOUCH) {
                touchRead(&touch_pos);
                // 过滤松手瞬间的 (0,0) 无效坐标
                if (touch_pos.px > 0 || touch_pos.py > 0) {
                    bool need_redraw = false;

                    if (!in_zoom_mode) {
                        // 刚点下屏幕时立即响应
                        last_tx = touch_pos.px;
                        last_ty = touch_pos.py;
                        in_zoom_mode = true;
                        need_redraw = true;
                    } else {
                        // 按住状态下，只有移动超过防抖死区或切换了倍率才刷新
                        if (abs(touch_pos.px - last_tx) >= TOUCH_DEADZONE ||
                            abs(touch_pos.py - last_ty) >= TOUCH_DEADZONE) {
                            last_tx = touch_pos.px;
                            last_ty = touch_pos.py;
                            need_redraw = true;
                        }
                        if (zoom_changed) {
                            need_redraw = true;
                        }
                    }

                    debounce_counter = DEBOUNCE_FRAMES;

                    if (need_redraw) {
                        update_hd_crop_scaled(last_tx, last_ty, bg_view_top);

                        memcpy(zoom_buffer, thumb_buffer, THUMB_SIZE);
                        draw_radar_rect_dynamic(zoom_buffer, last_tx, last_ty);
                        DC_FlushRange(zoom_buffer, THUMB_SIZE);
                        dmaCopy(zoom_buffer, bottom_vram, THUMB_SIZE);
                    }
                }
            }
            else {
                if (in_zoom_mode) {
                    debounce_counter--; 
                    
                    if (debounce_counter <= 0) {
                        in_zoom_mode = false;
                        DC_FlushRange(next_thumb_buffer, THUMB_SIZE);
                        dmaCopy(next_thumb_buffer, bgGetGfxPtr(bg_view_top), THUMB_SIZE);

                        DC_FlushRange(thumb_buffer, THUMB_SIZE);
                        dmaCopy(thumb_buffer, bottom_vram, THUMB_SIZE);
                    }
                }
            }
        }

        swiWaitForVBlank();
    }
    return 0;
}

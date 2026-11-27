#include <stdint.h>

#define FN(a, t) ((t)(uintptr_t)(a))
#define GET FN(0x065d9451, int (*)(int))
#define VECTOR_SIZE FN(0x065d946f, int (*)(int))
#define SET FN(0x065d93d7, void (*)(int, int))
#define GETIV FN(0x065d94ad, void (*)(int, int, int *))
#define SETIV FN(0x065d9413, void (*)(int, int, const int *))
#define GETFV FN(0x065d948d, void (*)(int, int, float *))
#define SETFV FN(0x065d93f3, void (*)(int, int, const float *))
#define GET_MATRIX FN(0x065d931f, void (*)(float *))
#define LOAD_MATRIX FN(0x065d9307, void (*)(const float *))
#define MENU_MATRIX FN(0x072e0b3b, void (*)(int, int, float, float))
#define CREATE FN(0x065d9e79, unsigned (*)(int, int, int, unsigned))
#define UPLOAD FN(0x065d9ef1, void (*)(unsigned, const void *, int, int, int, int, int, int))
#define DESTROY FN(0x065d9ea1, void (*)(unsigned))
#define DRAW FN(0x065da76f, void (*)(unsigned, int, int, int, int))
#define GET_ERROR FN(0x065d9281, unsigned (*)(void))
#define CONTEXT FN(0x065daab5, uintptr_t (*)(void))
#define FLUSH_UI_CACHE FN(0x072e1bc3, unsigned (*)(unsigned, unsigned))

enum {
    MATRIX_MODE = 0x1100, IMAGE_MATRIX = 0x1401,
    BLEND = 0x1104, SRC_OVER = 0x2001,
    IMAGE_MODE = 0x1105, NORMAL = 0x1f00,
    COLOR_TRANSFORM = 0x1170, COLOR_VALUES = 0x1171,
    IMAGE_QUALITY = 0x1103, NONANTIALIASED = 0x1200,
    RGBA_PRE = 2, BETTER = 4,
    SCISSORING = 0x1131, SCISSOR_RECTS = 0x1106
};

enum {
    ENGINE_MAGIC = 0x4D424733u, /* "MBG3" (v2.1: full-page + warm-reboot auto-recovery) */
    ASSET_BASE = 0x87C10000u,   /* 64 KiB compressed indices + 256-color palette */
    DECODE_BASE = 0x87C20000u,  /* 128 KiB decoded 8-bit index buffer */
    STAGING_BASE = 0x87C40000u, /* 512 KiB expanded RGBA32 upload buffer */
    PALETTE_BASE = 0x0B37430Cu, /* Runtime UI palette (dual-bank, reloaded from ROM on warm reboot) */
    PALETTE_STRIDE = 512u,
    PALETTE_SENTINEL_SLOT = 421u, /* Unused ROM-zero slot used to detect warm reboot cleanly */
    VG_BAD_HANDLE_ERROR = 0x1000u,
    MAX_ENCODED = 63488u,
    MAX_PIXELS = 131072u,
    FLAG_FILL_TAIL = 1u,        /* bit 0: fill short page tail in list-only mode */
    FLAG_FULL_PAGE = 2u,        /* bit 1: draw across entire 720x480 menu page */
    MENU_W = 720,
    MENU_H = 480
};

struct rect { uint16_t x, y, w, h; };

struct engine_config {
    uint32_t magic;
    uint32_t generation;
    uint32_t encoded_size;
    uint16_t tex_w;
    uint16_t tex_h;
    uint16_t palette_count;
    uint16_t quality;
    int16_t  x;
    int16_t  y;
    uint16_t disp_w;
    uint16_t disp_h;
    float    normal_alpha;
    float    selected_alpha;
    uint32_t flags;
    uint32_t ui_colors[4];      /* [cat_icon(420), sub_icon(422), title_text(250), list_text(423)] ABGR, 0=default */
};

struct engine_state {
    uint16_t mode;
    uint16_t busy;
    uint32_t visits;
    uint32_t draws;
    uint32_t uploads;
    uint32_t retired;
    uint32_t image;
    uint32_t context;
    uint32_t stage;
    uint32_t error;
    uint32_t loaded_gen;
    uint32_t selected;
    uint32_t ordinary;
    uint32_t tail_draws;
    uint32_t clipped;
    uint32_t clear_draws;
};

struct page_tracker {
    uint16_t rows;
    uint16_t max_y;
    uint16_t x0;
    uint16_t x1;
    uint16_t clear_drawn;
    uint16_t last_styles;
    uint16_t flushed_epoch;
    uint16_t last_evicted;
};

volatile struct engine_config engine_cfg __attribute__((section(".probe_config"))) = {0};
volatile struct engine_state engine_state __attribute__((section(".probe_state"))) = {0};
volatile struct page_tracker page_state __attribute__((section(".probe_state"))) = {0};

static int min_i(int a, int b) { return a < b ? a : b; }
static int max_i(int a, int b) { return a > b ? a : b; }
static int round_nonneg(float v) { return v <= 0.0f ? 0 : (int)(v + 0.5f); }

static void wipe_scratch(uint32_t pixels)
{
    volatile uint32_t *dec = (volatile uint32_t *)DECODE_BASE;
    uint32_t dec_words = (pixels + 3u) >> 2;
    for (uint32_t i = 0; i < dec_words; ++i)
        dec[i] = UINT32_MAX;
    volatile uint32_t *stg = (volatile uint32_t *)STAGING_BASE;
    for (uint32_t i = 0; i < pixels; ++i)
        stg[i] = UINT32_MAX;
}

static unsigned decode_lz(uint32_t encoded_size, uint32_t total_pixels)
{
    const uint8_t *src = (const uint8_t *)ASSET_BASE;
    uint8_t *out = (uint8_t *)DECODE_BASE;
    uint32_t pos = 0, used = 0;
    while (pos < encoded_size && used < total_pixels) {
        unsigned op = src[pos++];
        if (op & 128u) {
            unsigned count = (op & 127u) + 3u;
            if (pos + 2u > encoded_size || used + count > total_pixels)
                return 0;
            unsigned back = src[pos] | ((unsigned)src[pos + 1u] << 8);
            pos += 2u;
            if (back == 0u || back > used)
                return 0;
            while (count--) {
                out[used] = out[used - back];
                ++used;
            }
        } else {
            unsigned count = op + 1u;
            if (pos + count > encoded_size || used + count > total_pixels)
                return 0;
            while (count--)
                out[used++] = src[pos++];
        }
    }
    return pos == encoded_size && used == total_pixels;
}

static void load_texture(void)
{
    uint32_t w = engine_cfg.tex_w;
    uint32_t h = engine_cfg.tex_h;
    uint32_t enc = engine_cfg.encoded_size;
    uint32_t pal_n = engine_cfg.palette_count;
    if (w == 0 || w > 512u || h == 0 || h > 512u || w * h > MAX_PIXELS ||
        enc == 0 || enc > MAX_ENCODED || pal_n == 0 || pal_n > 256u) {
        engine_state.stage = 5;
        engine_state.error = 0xDEAD0001u;
        return;
    }
    uint32_t pixels = w * h;
    engine_state.stage = 1;
    if (!decode_lz(enc, pixels)) {
        wipe_scratch(pixels);
        engine_state.stage = 5;
        engine_state.error = 0xDEAD0002u;
        return;
    }

    const uint8_t *idx = (const uint8_t *)DECODE_BASE;
    const uint32_t *pal = (const uint32_t *)(ASSET_BASE + ((enc + 3u) & ~3u));
    volatile uint32_t *stg = (volatile uint32_t *)STAGING_BASE;
    for (uint32_t i = 0; i < pixels; ++i) {
        unsigned c = idx[i];
        stg[i] = c < pal_n ? pal[c] : 0u;
    }

    engine_state.stage = 2;
    unsigned image = CREATE(RGBA_PRE, (int)w, (int)h, BETTER);
    engine_state.error = GET_ERROR();
    if (!image || engine_state.error) {
        if (image) DESTROY(image);
        wipe_scratch(pixels);
        return;
    }

    engine_state.image = image;
    engine_state.stage = 3;
    UPLOAD(image, (const void *)STAGING_BASE, (int)(w * 4u), RGBA_PRE, 0, 0, (int)w, (int)h);
    engine_state.error = GET_ERROR();
    wipe_scratch(pixels);
    if (engine_state.error) {
        DESTROY(image);
        engine_state.image = 0;
        return;
    }
    ++engine_state.uploads;
}

static const uint16_t k_ui_slots[4] = {420u, 422u, 250u, 423u};

static void ensure_warm_boot_synced(void)
{
    if (engine_cfg.magic != ENGINE_MAGIC)
        return;

    volatile uint32_t *pal = (volatile uint32_t *)PALETTE_BASE;
    int need_flush = 0;

    if (pal[PALETTE_SENTINEL_SLOT] != ENGINE_MAGIC) {
        /* Warm reboot detected: firmware reloaded 0x0B37430C and recreated OpenVG context.
         * Discard stale VGImage handle WITHOUT calling vgDestroyImage so we never collide
         * with newly allocated firmware VGImage handles. */
        engine_state.image = 0;
        engine_state.context = 0;
        engine_state.loaded_gen = 0;
        engine_state.error = 0;
        engine_state.retired = 0;
        pal[PALETTE_SENTINEL_SLOT] = ENGINE_MAGIC;
        need_flush = 1;
    }

    for (unsigned i = 0; i < 4u; ++i) {
        uint32_t c = engine_cfg.ui_colors[i];
        if (c) {
            unsigned s = k_ui_slots[i];
            if (pal[s] != c || pal[s + PALETTE_STRIDE] != c) {
                pal[s] = c;
                pal[s + PALETTE_STRIDE] = c;
                need_flush = 1;
            }
        }
    }

    uint16_t req_epoch = (uint16_t)(engine_cfg.flags >> 16);
    if (req_epoch != page_state.flushed_epoch) {
        page_state.flushed_epoch = req_epoch;
        need_flush = 1;
    }
    if (need_flush)
        page_state.last_evicted = (uint16_t)FLUSH_UI_CACHE(65535u, 0u);
}

static int prepare_texture(uintptr_t context)
{
    ensure_warm_boot_synced();
    unsigned action = engine_state.mode;
    if (action == 2u) {
        if (context && engine_state.image && context == engine_state.context) {
            DESTROY(engine_state.image);
            engine_state.image = 0;
            engine_state.loaded_gen = 0;
        }
        if (!engine_state.image)
            engine_state.retired = 1;
        return 0;
    }
    if (action != 1u || !context || engine_cfg.magic != ENGINE_MAGIC || engine_cfg.generation == 0u)
        return 0;

    if (engine_state.image && engine_state.context != context) {
        engine_state.image = 0;
        engine_state.loaded_gen = 0;
    }

    if (engine_state.loaded_gen != engine_cfg.generation) {
        if (engine_state.image && engine_state.context == context) {
            DESTROY(engine_state.image);
            engine_state.image = 0;
        }
        if (!engine_state.image) {
            engine_state.error = 0;
            engine_state.retired = 0;
            engine_state.context = context;
            engine_state.loaded_gen = engine_cfg.generation;
            load_texture();
        }
    }
    return engine_state.image && !engine_state.error &&
           engine_state.context == context &&
           engine_state.loaded_gen == engine_cfg.generation;
}

static void draw_image(const int *clip, int selected)
{
    float alpha = selected ? engine_cfg.selected_alpha : engine_cfg.normal_alpha;
    if (alpha <= 0.002f) return;
    if (alpha > 1.0f) alpha = 1.0f;

    int was_scissoring = GET(SCISSORING);
    int matrix_mode = GET(MATRIX_MODE), blend = GET(BLEND), image_mode = GET(IMAGE_MODE);
    int transform = GET(COLOR_TRANSFORM), quality = GET(IMAGE_QUALITY);
    int scissor_count = VECTOR_SIZE(SCISSOR_RECTS);
    int scissor[32];
    float saved[9], saved_color[8];
    if (scissor_count < 0 || scissor_count > 32 || (scissor_count & 3)) return;
    if (scissor_count) GETIV(SCISSOR_RECTS, scissor_count, scissor);

    int eff_clip[4] = {clip[0], clip[1], clip[2], clip[3]};
    if (was_scissoring) {
        if (scissor_count != 4) {
            ++engine_state.clipped;
            return;
        }
        int l = max_i(eff_clip[0], scissor[0]);
        int b = max_i(eff_clip[1], scissor[1]);
        int r = min_i(eff_clip[0] + eff_clip[2], scissor[0] + scissor[2]);
        int t = min_i(eff_clip[1] + eff_clip[3], scissor[1] + scissor[3]);
        if (r <= l || t <= b) return;
        eff_clip[0] = l;
        eff_clip[1] = b;
        eff_clip[2] = r - l;
        eff_clip[3] = t - b;
    }

    SETIV(SCISSOR_RECTS, 4, eff_clip);
    SET(SCISSORING, 1);
    SET(MATRIX_MODE, IMAGE_MATRIX);
    GET_MATRIX(saved);

    float scale_x = (float)engine_cfg.disp_w / (float)engine_cfg.tex_w;
    float scale_y = (float)engine_cfg.disp_h / (float)engine_cfg.tex_h;
    MENU_MATRIX(engine_cfg.x, engine_cfg.y, scale_x, scale_y);

    SET(BLEND, SRC_OVER);
    SET(IMAGE_MODE, NORMAL);
    unsigned q = engine_cfg.quality <= 2u ? engine_cfg.quality : 0u;
    SET(IMAGE_QUALITY, (int)(NONANTIALIASED + q));

    int use_ct = alpha < 0.998f;
    if (use_ct) {
        float ct[8] = {1.0f, 1.0f, 1.0f, alpha, 0.0f, 0.0f, 0.0f, 0.0f};
        GETFV(COLOR_VALUES, 8, saved_color);
        SETFV(COLOR_VALUES, 8, ct);
        SET(COLOR_TRANSFORM, 1);
    } else if (transform) {
        SET(COLOR_TRANSFORM, 0);
    }

    DRAW(engine_state.image, 0, 0, engine_cfg.tex_w, engine_cfg.tex_h);

    if (use_ct) SETFV(COLOR_VALUES, 8, saved_color);
    SET(COLOR_TRANSFORM, transform);
    SET(IMAGE_QUALITY, quality);
    SET(IMAGE_MODE, image_mode);
    SET(BLEND, blend);
    LOAD_MATRIX(saved);
    SET(MATRIX_MODE, matrix_mode);
    SET(SCISSORING, was_scissoring);
    if (scissor_count) SETIV(SCISSOR_RECTS, scissor_count, scissor);
    unsigned err = GET_ERROR();
    if (err == VG_BAD_HANDLE_ERROR) {
        engine_state.image = 0;
        engine_state.context = 0;
        engine_state.loaded_gen = 0;
        engine_state.error = 0;
        return;
    }
    engine_state.error = err;
    ++engine_state.draws;
}

static int draw_clipped(int rx0, int top, int rx1, int bottom, int selected)
{
    int img_x = engine_cfg.x;
    int img_w = engine_cfg.disp_w;
    const float *const layout = (const float *)0x0b14c7ac;
    float sx = layout[8], sy = layout[9], ox = layout[10], oy = layout[11];
    if (bottom <= top || img_w <= 0 || engine_cfg.disp_h == 0 ||
        sx < 0.5f || sx > 4.0f || sy < 0.5f || sy > 4.0f ||
        oy < 400.0f || oy > 2048.0f)
        return 0;
    int left = round_nonneg(max_i(rx0, img_x) * sx + ox);
    int right = round_nonneg(min_i(rx1, img_x + img_w) * sx + ox);
    int low = round_nonneg(oy - bottom * sy);
    int high = round_nonneg(oy - top * sy);
    if (right <= left || high <= low)
        return 0;
    int clip[4] = {left, low, right - left, high - low};
    engine_state.stage = 4;
    draw_image(clip, selected);
    return 1;
}

void queue_probe_clear(int menu_id, const uint8_t *bg_info)
{
    (void)menu_id;
    page_state.clear_drawn = 0;
    engine_state.busy = 1;
    ensure_warm_boot_synced();
    if (!bg_info || bg_info[0] == 0xFFu) {
        engine_state.busy = 0;
        return;
    }
    uintptr_t context = CONTEXT();
    if (prepare_texture(context) && (engine_cfg.flags & FLAG_FULL_PAGE)) {
        int img_y = engine_cfg.y;
        int end_y = img_y + (int)engine_cfg.disp_h;
        int top = max_i(0, img_y);
        int bottom = min_i(MENU_H, end_y);
        if (bottom > top && draw_clipped(0, top, MENU_W, bottom, 0)) {
            page_state.clear_drawn = 1;
            ++engine_state.clear_draws;
        }
    }
    engine_state.busy = 0;
}

void queue_probe_sidebar(int y0, int y1, int x0, int x1)
{
    if (y1 <= y0 || x1 <= x0 || x1 > (int)MENU_W || y1 > (int)MENU_H)
        return;
    if (engine_state.mode != 1 || engine_state.error || !engine_state.image)
        return;
    if (engine_cfg.magic != ENGINE_MAGIC || !(engine_cfg.flags & FLAG_FULL_PAGE))
        return;
    if (((const volatile uint32_t *)PALETTE_BASE)[PALETTE_SENTINEL_SLOT] != ENGINE_MAGIC)
        return;
    uintptr_t context = CONTEXT();
    if (!context || context != engine_state.context || engine_state.loaded_gen != engine_cfg.generation)
        return;
    engine_state.busy = 1;
    int img_y = engine_cfg.y;
    int end_y = img_y + (int)engine_cfg.disp_h;
    int top = max_i(y0, img_y);
    int bottom = min_i(y1, end_y);
    if (bottom > top) {
        if (draw_clipped(x0, top, x1, bottom, 0))
            ++engine_state.clear_draws;
    }
    engine_state.busy = 0;
}

void queue_probe_page_begin(void)
{
    page_state.rows = 0;
    page_state.max_y = 0;
    page_state.x0 = 0;
    page_state.x1 = 0;
}

void queue_probe_page_end(void)
{
    uint16_t did_clear = page_state.clear_drawn;
    page_state.clear_drawn = 0;
    if (did_clear)
        return;
    if (engine_state.mode != 1 || engine_state.error || !engine_state.image)
        return;
    if (engine_cfg.magic != ENGINE_MAGIC || !(engine_cfg.flags & FLAG_FILL_TAIL))
        return;
    if (((const volatile uint32_t *)PALETTE_BASE)[PALETTE_SENTINEL_SLOT] != ENGINE_MAGIC)
        return;
    int end_y = engine_cfg.y + (int)engine_cfg.disp_h;
    if (!page_state.rows || page_state.max_y >= end_y)
        return;
    int top = max_i(page_state.max_y, engine_cfg.y);
    uintptr_t context = CONTEXT();
    if (!context || context != engine_state.context || engine_state.loaded_gen != engine_cfg.generation)
        return;
    engine_state.busy = 1;
    if (draw_clipped(page_state.x0, top, page_state.x1, end_y, 0))
        ++engine_state.tail_draws;
    engine_state.busy = 0;
}

void queue_probe_row(const struct rect *rect, unsigned mode, unsigned index, const uint8_t *style_ptr)
{
    if (!rect || index >= 10 || rect->w < 300 || rect->h < 30 || rect->h > 120)
        return;
    engine_state.busy = 1;
    ++engine_state.visits;
    uint16_t row_bottom = rect->y + rect->h;
    if (row_bottom > page_state.max_y) page_state.max_y = row_bottom;
    page_state.x0 = rect->x;
    page_state.x1 = rect->x + rect->w;
    ++page_state.rows;
    if (style_ptr)
        page_state.last_styles = (uint16_t)style_ptr[0] | ((uint16_t)style_ptr[1] << 8);

    uintptr_t context = CONTEXT();
    if (prepare_texture(context)) {
        /* If clear hook already drew the background and 0x87397AA6 skipped filling this row, don't double-blend. */
        int row_bg_drawn = (style_ptr != 0 && style_ptr[index & 1u] < 3u);
        if (!page_state.clear_drawn || row_bg_drawn) {
            int img_y = engine_cfg.y;
            int end_y = img_y + (int)engine_cfg.disp_h;
            int top = max_i(rect->y, img_y);
            int bottom = min_i(row_bottom, end_y);
            if (bottom > top) {
                int selected = (mode == 0 || mode == 3);
                if (draw_clipped(rect->x, top, rect->x + rect->w, bottom, selected)) {
                    if (selected) ++engine_state.selected;
                    else ++engine_state.ordinary;
                }
            }
        }
    }
    engine_state.busy = 0;
}

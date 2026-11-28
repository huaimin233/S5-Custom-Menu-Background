"""Windows Tkinter GUI for DC-S5 OpenVG menu background & UI color live customization."""
import json
from pathlib import Path
import threading
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

import menu_bg_core as core
from PIL import Image, ImageTk

ROOT = Path(__file__).resolve().parent
LAST_CONFIG_FILE = ROOT / "last_config.json"
PRESETS_FILE = ROOT / "presets.json"
DEFAULT_IMG = ROOT / "assets" / "default_character.png"
BACKDROP_IMG = ROOT / "assets" / "menu_backdrop.png"

# Preview canvas uses exact 720x480 menu coordinate space (1:1 with engine_cfg x, y, disp_w, disp_h!)
CANVAS_W, CANVAS_H = core.MENU_W, core.MENU_H
HANDLE_SIZE = 10

X_MIN, X_MAX = -360, 720
Y_MIN, Y_MAX = -240, 480
W_MIN, W_MAX = 32, 1080
H_MIN, H_MAX = 32, 720


def build_backdrop_layers(path: Path) -> dict[str, Image.Image]:
    """Split clean 960x640 S5 menu screenshot into backdrop, fixed foreground (selected icons, red borders,
    selected row text), and 4 independent tintable masks for unselected UI elements."""
    full = Image.open(path).convert("RGBA").resize((CANVAS_W, CANVAS_H), Image.Resampling.LANCZOS)
    px = full.load()

    fg_fixed_full = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    fg_fixed_full_px = fg_fixed_full.load()
    fg_fixed_pane = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    fg_fixed_pane_px = fg_fixed_pane.load()

    sel_mask = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    sel_px = sel_mask.load()
    pane_mask = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    pane_px = pane_mask.load()

    # 4 tintable alpha masks (intensity-based for crisp anti-aliased preview tinting)
    m_cat = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    m_sub = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    m_title = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    m_list = Image.new("L", (CANVAS_W, CANVAS_H), 0)
    cat_px, sub_px, title_px, list_px = m_cat.load(), m_sub.load(), m_title.load(), m_list.load()

    for y in range(CANVAS_H):
        for x in range(CANVAS_W):
            r, g, b, _ = px[x, y]
            in_pane = (core.LIST_X0 <= x < core.LIST_X1 and core.LIST_Y0 <= y < core.LIST_Y1)
            is_neutral = (max(r, g, b) - min(r, g, b) < 16)
            is_dark_bg = (r < 28 and g < 28 and b < 28 and is_neutral)

            if in_pane:
                pane_px[x, y] = 255
                is_yellow = (r > 200 and 120 < g < 220 and b < 70)
                if y < 105:
                    # Selected yellow row: text/icon stays fixed black
                    sel_px[x, y] = 255
                    if not is_yellow:
                        fg_fixed_full_px[x, y] = (r, g, b, 255)
                        fg_fixed_pane_px[x, y] = (r, g, b, 255)
                else:
                    if not is_dark_bg:
                        if is_neutral:
                            # Normal row light-gray text & value icons (#DCDCDC = 220)
                            a = min(255, int(max(0, max(r, g, b) - 18) * 255 / 202))
                            list_px[x, y] = a
                        else:
                            fg_fixed_full_px[x, y] = (r, g, b, 255)
                            fg_fixed_pane_px[x, y] = (r, g, b, 255)
            else:
                if not is_dark_bg:
                    if is_neutral:
                        lum = max(r, g, b)
                        if x < 84 and y >= 120:
                            # Unselected left category icons (~#646464 = 100)
                            cat_px[x, y] = min(255, int(max(0, lum - 12) * 255 / 92))
                        elif 90 <= x < 162 and y >= 95:
                            # Unselected second sub-tab icons (~#646464 = 100)
                            sub_px[x, y] = min(255, int(max(0, lum - 12) * 255 / 92))
                        elif x >= 155 and y < 44:
                            # Top title text ("画质 1", ~#DCDCDC = 220)
                            title_px[x, y] = min(255, int(max(0, lum - 12) * 255 / 208))
                        else:
                            fg_fixed_full_px[x, y] = (r, g, b, 255)
                    else:
                        # Red active icons & red borders stay unchanged!
                        fg_fixed_full_px[x, y] = (r, g, b, 255)

    return {
        "backdrop": full,
        "fg_fixed_full": fg_fixed_full,
        "fg_fixed_pane": fg_fixed_pane,
        "pane_mask": pane_mask,
        "sel_mask": sel_mask,
        "cat_icon": m_cat,
        "sub_icon": m_sub,
        "title_text": m_title,
        "list_text": m_list,
    }


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = core.normalize_hex_color(hex_color)[1:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _tint_mask(mask: Image.Image, hex_color: str) -> Image.Image:
    r, g, b = _hex_to_rgb(hex_color)
    solid = Image.new("RGBA", mask.size, (r, g, b, 255))
    solid.putalpha(mask)
    return solid


class MenuBgApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Lumix DC-S5 菜单背景与配色实时调整工具 (OpenVG 全屏自由版)")
        self.resizable(False, False)

        self.layers = build_backdrop_layers(BACKDROP_IMG)
        self.backdrop = self.layers["backdrop"]
        self.full_mask = Image.new("L", (CANVAS_W, CANVAS_H), 255)
        self.src_image: Image.Image | None = None
        self.encoded_cache: dict | None = None
        self.encoded_key = None
        self.preview_tk = None
        self.busy = False
        self.drag_mode = None
        self.drag_start = (0, 0)
        self.drag_orig = (0, 0, 0, 0)
        self.engine_installed = False
        self.auto_sync_job = None
        self.color_swatches: dict[str, tk.Button] = {}

        # Tk Variables
        self.var_image = tk.StringVar(value=str(DEFAULT_IMG) if DEFAULT_IMG.is_file() else "")
        self.var_auto_trim = tk.BooleanVar(value=True)
        self.var_remove_white = tk.BooleanVar(value=False)
        self.var_keep_aspect = tk.BooleanVar(value=True)
        self.var_full_page = tk.BooleanVar(value=True)
        self.var_fill_tail = tk.BooleanVar(value=True)
        self.var_auto_sync = tk.BooleanVar(value=False)

        self.var_x = tk.IntVar(value=0)
        self.var_y = tk.IntVar(value=0)
        self.var_w = tk.IntVar(value=720)
        self.var_h = tk.IntVar(value=480)
        self.var_normal_alpha = tk.DoubleVar(value=50.0)
        self.var_selected_alpha = tk.DoubleVar(value=35.0)
        self.var_tex_size = tk.IntVar(value=192)
        self.var_colors = tk.IntVar(value=160)
        self.var_quality = tk.IntVar(value=0)
        self.var_status = tk.StringVar(value="未检查相机连接（点击右上角「刷新状态」）")
        self.var_asset_info = tk.StringVar(value="素材信息: 未编码")
        self.var_progress_text = tk.StringVar(value="就绪")

        # UI text/icon color variables (unselected state only; selected colors stay unchanged)
        self.ui_color_vars = {
            k: tk.StringVar(value=v) for k, v in core.UI_COLOR_DEFAULTS.items()
        }

        self._load_saved_config()
        self._build_ui()
        self._refresh_color_swatches()
        self._reload_source_image(update_aspect=False)
        self._refresh_preview()
        self.after(200, self.on_refresh_status)

    def _get_ui_colors(self) -> dict[str, str]:
        return {k: core.normalize_hex_color(v.get()) for k, v in self.ui_color_vars.items()}

    def _load_saved_config(self):
        if not LAST_CONFIG_FILE.exists():
            return
        try:
            d = json.loads(LAST_CONFIG_FILE.read_text(encoding="utf-8"))
            if d.get("image") and Path(d["image"]).exists():
                self.var_image.set(d["image"])
            for k, v in (
                ("auto_trim", self.var_auto_trim),
                ("remove_white", self.var_remove_white),
                ("keep_aspect", self.var_keep_aspect),
                ("full_page", self.var_full_page),
                ("fill_tail", self.var_fill_tail),
                ("x", self.var_x),
                ("y", self.var_y),
                ("w", self.var_w),
                ("h", self.var_h),
                ("normal_alpha", self.var_normal_alpha),
                ("selected_alpha", self.var_selected_alpha),
                ("tex_size", self.var_tex_size),
                ("colors", self.var_colors),
                ("quality", self.var_quality),
            ):
                if k in d:
                    v.set(d[k])
            if isinstance(d.get("ui_colors"), dict):
                for ck, var in self.ui_color_vars.items():
                    if ck in d["ui_colors"]:
                        var.set(core.normalize_hex_color(d["ui_colors"][ck]))
        except Exception:
            pass

    def _save_current_config(self):
        d = {
            "image": self.var_image.get(),
            "auto_trim": self.var_auto_trim.get(),
            "remove_white": self.var_remove_white.get(),
            "keep_aspect": self.var_keep_aspect.get(),
            "full_page": self.var_full_page.get(),
            "fill_tail": self.var_fill_tail.get(),
            "x": self.var_x.get(),
            "y": self.var_y.get(),
            "w": self.var_w.get(),
            "h": self.var_h.get(),
            "normal_alpha": round(self.var_normal_alpha.get(), 1),
            "selected_alpha": round(self.var_selected_alpha.get(), 1),
            "tex_size": self.var_tex_size.get(),
            "colors": self.var_colors.get(),
            "quality": self.var_quality.get(),
            "ui_colors": self._get_ui_colors(),
        }
        LAST_CONFIG_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

    def _build_ui(self):
        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)

        # Top status bar
        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="相机状态:").pack(side="left")
        ttk.Label(top, textvariable=self.var_status, foreground="#0b57d0").pack(side="left", padx=(6, 12))
        self.btn_refresh = ttk.Button(top, text="刷新状态", command=self.on_refresh_status, width=10)
        self.btn_refresh.pack(side="right")
        ttk.Label(top, text="注意：修改时相机需停留在菜单页面", foreground="#c2410c").pack(side="right", padx=(0, 12))

        body = ttk.Frame(main)
        body.pack(fill="both", expand=True)

        # Left: WYSIWYG S5 menu preview canvas + UI color customization panel below it
        left = ttk.Frame(body)
        left.pack(side="left", padx=(0, 12), anchor="n")

        self.canvas = tk.Canvas(left, width=CANVAS_W, height=CANVAS_H, bg="#000", highlightthickness=1, highlightbackground="#555")
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)

        hint = ttk.Label(
            left,
            text="提示：可在整个 720×480 菜单区【自由拖动】和缩放；左侧图标、红线、标题与列表文字自动盖在图片上方。",
            foreground="#555",
        )
        hint.pack(anchor="w", pady=(5, 0))

        # UI Text & Icon Colors Panel (under canvas — spacious, clean, and keeps window height balanced!)
        sec_col = ttk.LabelFrame(left, text="菜单文字与图标颜色（仅修改未选中状态，选中高亮色保持原厂不变）", padding=(8, 6))
        sec_col.pack(fill="x", pady=(6, 0))

        row_sw = ttk.Frame(sec_col)
        row_sw.pack(fill="x")
        items = (
            ("cat_icon", "左大类图标"),
            ("sub_icon", "二级子栏图标"),
            ("title_text", "顶部标题/页码"),
            ("list_text", "列表普通文字"),
        )
        for key, label in items:
            cell = ttk.Frame(row_sw)
            cell.pack(side="left", expand=True, fill="x", padx=(0, 6))
            btn = tk.Button(
                cell,
                text=" ",
                width=3,
                relief="solid",
                bd=1,
                cursor="hand2",
                command=lambda k=key, lbl=label: self._pick_ui_color(k, lbl),
            )
            btn.pack(side="left", padx=(0, 5))
            self.color_swatches[key] = btn
            ttk.Label(cell, text=label).pack(side="left")

        row_cact = ttk.Frame(sec_col)
        row_cact.pack(fill="x", pady=(6, 0))
        ttk.Label(row_cact, text="快捷配色:").pack(side="left", padx=(0, 6))
        ttk.Button(row_cact, text="全白清晰", width=8, command=lambda: self._apply_color_preset("white")).pack(side="left", padx=(0, 4))
        ttk.Button(row_cact, text="冰蓝亮色", width=8, command=lambda: self._apply_color_preset("cyan")).pack(side="left", padx=(0, 4))
        ttk.Button(row_cact, text="暖金亮色", width=8, command=lambda: self._apply_color_preset("gold")).pack(side="left", padx=(0, 4))
        ttk.Button(row_cact, text="樱粉亮色", width=8, command=lambda: self._apply_color_preset("pink")).pack(side="left", padx=(0, 8))
        self.btn_color_reset = ttk.Button(row_cact, text="还原原厂色", width=10, command=self.on_reset_colors)
        self.btn_color_reset.pack(side="right")
        self.btn_color_sync = ttk.Button(row_cact, text="同步配色 (秒生效)", width=15, command=self.on_apply_colors)
        self.btn_color_sync.pack(side="right", padx=(0, 6))

        # Progress bar under color panel
        prog_frame = ttk.Frame(left)
        prog_frame.pack(fill="x", pady=(8, 0))
        self.progress = ttk.Progressbar(prog_frame, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Label(prog_frame, textvariable=self.var_progress_text, width=34, anchor="e").pack(side="right")

        # Right: background image controls
        right = ttk.Frame(body, width=360)
        right.pack(side="right", fill="y", anchor="n")

        # Section 1: Image source & encoding
        sec_img = ttk.LabelFrame(right, text="1. 图片与清晰度", padding=8)
        sec_img.pack(fill="x", pady=(0, 8))

        row_file = ttk.Frame(sec_img)
        row_file.pack(fill="x")
        ttk.Entry(row_file, textvariable=self.var_image, width=28).pack(side="left", fill="x", expand=True)
        ttk.Button(row_file, text="选图...", width=7, command=self.on_pick_image).pack(side="right", padx=(6, 0))

        row_opt = ttk.Frame(sec_img)
        row_opt.pack(fill="x", pady=(6, 0))
        ttk.Checkbutton(row_opt, text="自动裁透明边", variable=self.var_auto_trim, command=self._on_img_opt_changed).pack(side="left")
        ttk.Checkbutton(row_opt, text="去纯白底色", variable=self.var_remove_white, command=self._on_img_opt_changed).pack(side="left", padx=(10, 0))
        ttk.Checkbutton(row_opt, text="锁宽高比", variable=self.var_keep_aspect).pack(side="right")

        row_tex = ttk.Frame(sec_img)
        row_tex.pack(fill="x", pady=(6, 0))
        ttk.Label(row_tex, text="纹理边长:").pack(side="left")
        cb_tex = ttk.Combobox(row_tex, textvariable=self.var_tex_size, values=(96, 128, 160, 192, 224, 256, 288, 320, 360), width=6, state="readonly")
        cb_tex.pack(side="left", padx=(4, 12))
        cb_tex.bind("<<ComboboxSelected>>", lambda _e: self._invalidate_encode())

        ttk.Label(row_tex, text="色数:").pack(side="left")
        cb_col = ttk.Combobox(row_tex, textvariable=self.var_colors, values=(96, 128, 160, 200, 256), width=5, state="readonly")
        cb_col.pack(side="left", padx=(4, 0))
        cb_col.bind("<<ComboboxSelected>>", lambda _e: self._invalidate_encode())

        ttk.Label(sec_img, textvariable=self.var_asset_info, foreground="#444").pack(anchor="w", pady=(6, 0))

        # Section 2: Position & size
        sec_geo = ttk.LabelFrame(right, text="2. 位置与大小 (全菜单自由摆放 · 实时生效)", padding=8)
        sec_geo.pack(fill="x", pady=(0, 8))

        self._add_slider(sec_geo, "X 坐标", self.var_x, X_MIN, X_MAX, 1, self._on_param_changed)
        self._add_slider(sec_geo, "Y 坐标", self.var_y, Y_MIN, Y_MAX, 1, self._on_param_changed)
        self._add_slider(sec_geo, "宽度 W", self.var_w, W_MIN, W_MAX, 1, self._on_w_changed)
        self._add_slider(sec_geo, "高度 H", self.var_h, H_MIN, H_MAX, 1, self._on_h_changed)

        row_align = ttk.Frame(sec_geo)
        row_align.pack(fill="x", pady=(4, 0))
        ttk.Button(row_align, text="铺满全屏", width=8, command=lambda: self._apply_quick_layout("full_cover")).pack(side="left", padx=(0, 4))
        ttk.Button(row_align, text="全屏居中", width=8, command=lambda: self._apply_quick_layout("full_fit")).pack(side="left", padx=(0, 4))
        ttk.Button(row_align, text="铺满列表", width=8, command=lambda: self._apply_quick_layout("list_fill")).pack(side="left", padx=(0, 4))
        ttk.Button(row_align, text="右下角", width=7, command=lambda: self._apply_quick_layout("br")).pack(side="left")

        # Section 3: Opacity & render options
        sec_vis = ttk.LabelFrame(right, text="3. 覆盖范围与不透明度 (实时生效)", padding=8)
        sec_vis.pack(fill="x", pady=(0, 8))

        self._add_slider(sec_vis, "普通/背景%", self.var_normal_alpha, 0, 100, 1, self._on_param_changed, fmt="{:.0f}%")
        self._add_slider(sec_vis, "选中行 %", self.var_selected_alpha, 0, 100, 1, self._on_param_changed, fmt="{:.0f}%")

        row_scope = ttk.Frame(sec_vis)
        row_scope.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(
            row_scope,
            text="覆盖整个菜单页（含左栏与标题）",
            variable=self.var_full_page,
            command=self._on_scope_changed,
        ).pack(side="left")

        row_render = ttk.Frame(sec_vis)
        row_render.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(row_render, text="列表模式短页补齐", variable=self.var_fill_tail, command=self._on_param_changed).pack(side="left")
        ttk.Label(row_render, text="滤波:").pack(side="left", padx=(10, 2))
        cb_q = ttk.Combobox(row_render, textvariable=self.var_quality, values=(0, 1, 2), width=3, state="readonly")
        cb_q.pack(side="left")
        cb_q.bind("<<ComboboxSelected>>", lambda _e: self._on_param_changed())

        ttk.Checkbutton(
            sec_vis,
            text="调整参数/配色后自动同步到相机",
            variable=self.var_auto_sync,
        ).pack(anchor="w", pady=(4, 0))

        # Section 4: Actions
        sec_act = ttk.LabelFrame(right, text="4. 相机同步与控制", padding=8)
        sec_act.pack(fill="x")

        self.btn_deploy = ttk.Button(sec_act, text="部署 / 热换图到相机", command=self.on_deploy_or_swap)
        self.btn_deploy.pack(fill="x", pady=(0, 6))

        self.btn_tune = ttk.Button(sec_act, text="同步位置 / 大小 / 透明度 / 配色 (秒生效)", command=self.on_apply_live)
        self.btn_tune.pack(fill="x", pady=(0, 6))

        row_ctl = ttk.Frame(sec_act)
        row_ctl.pack(fill="x", pady=(0, 6))
        self.btn_on = ttk.Button(row_ctl, text="开启显示", command=lambda: self.on_toggle(True), width=10)
        self.btn_on.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_off = ttk.Button(row_ctl, text="暂停隐藏", command=lambda: self.on_toggle(False), width=10)
        self.btn_off.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.btn_uninst = ttk.Button(row_ctl, text="安全卸载", command=self.on_uninstall, width=10)
        self.btn_uninst.pack(side="left", expand=True, fill="x")

        row_pre = ttk.Frame(sec_act)
        row_pre.pack(fill="x")
        ttk.Button(row_pre, text="保存预设", command=self.on_save_preset, width=10).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(row_pre, text="读取预设", command=self.on_load_preset, width=10).pack(side="left", expand=True, fill="x")

    def _add_slider(self, parent, label, var, lo, hi, step, cmd, fmt="{:.0f}"):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=label, width=9).pack(side="left")
        val_lbl = ttk.Label(row, width=5, anchor="e")
        val_lbl.pack(side="right")

        def update_lbl(*_):
            val_lbl.config(text=fmt.format(var.get()))

        var.trace_add("write", update_lbl)
        update_lbl()

        scale = ttk.Scale(row, from_=lo, to=hi, variable=var, command=lambda _v: self._slider_cb(var, step, cmd))
        scale.pack(side="left", fill="x", expand=True, padx=4)
        scale.bind("<ButtonRelease-1>", lambda _e: self._maybe_auto_sync())

    def _slider_cb(self, var, step, cmd):
        if isinstance(var, tk.IntVar):
            var.set(int(round(var.get() / step) * step))
        else:
            var.set(round(var.get() / step) * step)
        cmd()

    def _set_busy(self, busy: bool):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for b in (
            self.btn_deploy, self.btn_tune, self.btn_on, self.btn_off,
            self.btn_uninst, self.btn_refresh, self.btn_color_sync, self.btn_color_reset,
        ):
            b.config(state=state)

    def _refresh_color_swatches(self):
        for key, btn in self.color_swatches.items():
            hex_col = core.normalize_hex_color(self.ui_color_vars[key].get())
            btn.config(bg=hex_col, activebackground=hex_col)

    def _pick_ui_color(self, key: str, label: str):
        cur = self.ui_color_vars[key].get()
        _rgb, chosen = colorchooser.askcolor(color=cur, title=f"选择「{label}」颜色（未选中状态）", parent=self)
        if chosen:
            self.ui_color_vars[key].set(core.normalize_hex_color(chosen))
            self._refresh_color_swatches()
            self._refresh_preview()
            if self.var_auto_sync.get() and not self.busy:
                self.on_apply_colors()

    def _apply_color_preset(self, preset: str):
        presets = {
            "white": {"cat_icon": "#FFFFFF", "sub_icon": "#FFFFFF", "title_text": "#FFFFFF", "list_text": "#FFFFFF"},
            "cyan": {"cat_icon": "#BAE6FD", "sub_icon": "#7DD3FC", "title_text": "#E0F2FE", "list_text": "#F0F9FF"},
            "gold": {"cat_icon": "#FDE68A", "sub_icon": "#FCD34D", "title_text": "#FEF08A", "list_text": "#FFFBEB"},
            "pink": {"cat_icon": "#FBCFE8", "sub_icon": "#F9A8D4", "title_text": "#FCE7F3", "list_text": "#FFF1F2"},
        }
        if preset in presets:
            for k, v in presets[preset].items():
                self.ui_color_vars[k].set(v)
            self._refresh_color_swatches()
            self._refresh_preview()
            if self.var_auto_sync.get() and not self.busy:
                self.on_apply_colors()

    def _reload_source_image(self, update_aspect=True):
        path = Path(self.var_image.get())
        if not path.is_file():
            self.src_image = None
            self.var_asset_info.set("素材信息: 请选择有效图片文件")
            return
        try:
            self.src_image = core.prepare_source_image(
                path,
                auto_trim=self.var_auto_trim.get(),
                remove_white_bg=self.var_remove_white.get(),
            )
            if update_aspect and self.var_keep_aspect.get() and self.src_image:
                iw, ih = self.src_image.size
                w = self.var_w.get()
                h = max(H_MIN, min(H_MAX, round(w * ih / iw)))
                self.var_h.set(h)
            self._invalidate_encode()
        except Exception as e:
            messagebox.showerror("加载图片失败", str(e))

    def _invalidate_encode(self):
        self.encoded_cache = None
        self.encoded_key = None
        if self.src_image:
            w, h = self.src_image.size
            self.var_asset_info.set(f"原图裁剪后: {w}×{h} · 点击部署时将按 {self.var_tex_size.get()}px / {self.var_colors.get()}色 压缩")
        self._refresh_preview()

    def _ensure_encoded(self) -> dict:
        if not self.src_image:
            raise RuntimeError("请先选择一张图片。")
        key = (
            self.var_image.get(),
            self.var_auto_trim.get(),
            self.var_remove_white.get(),
            self.var_tex_size.get(),
            self.var_colors.get(),
        )
        if self.encoded_cache is not None and self.encoded_key == key:
            return self.encoded_cache
        meta = core.load_meta()
        asset = core.encode_image_asset(
            self.src_image,
            max_dim=self.var_tex_size.get(),
            colors=self.var_colors.get(),
            max_encoded=meta["max_encoded"],
            max_pixels=meta["max_pixels"],
        )
        self.encoded_cache = asset
        self.encoded_key = key
        kb = len(asset["blob"]) / 1024.0
        self.var_asset_info.set(
            f"纹理 {asset['tex_w']}×{asset['tex_h']} ({asset['colors_used']}色) · {kb:.1f} KB · 预计写入 ~{asset['est_seconds']:.0f}s"
        )
        return asset

    def _on_img_opt_changed(self):
        self._reload_source_image(update_aspect=True)

    def _on_scope_changed(self):
        self._refresh_preview()
        self._maybe_auto_sync()

    def _on_w_changed(self):
        if self.var_keep_aspect.get() and self.src_image:
            iw, ih = self.src_image.size
            self.var_h.set(max(H_MIN, min(H_MAX, round(self.var_w.get() * ih / iw))))
        self._on_param_changed()

    def _on_h_changed(self):
        if self.var_keep_aspect.get() and self.src_image:
            iw, ih = self.src_image.size
            self.var_w.set(max(W_MIN, min(W_MAX, round(self.var_h.get() * iw / ih))))
        self._on_param_changed()

    def _on_param_changed(self):
        self._refresh_preview()

    def _apply_quick_layout(self, preset: str):
        if preset == "full_cover":
            self.var_full_page.set(True)
            if self.src_image and self.var_keep_aspect.get():
                iw, ih = self.src_image.size
                scale = max(CANVAS_W / iw, CANVAS_H / ih)
                w = max(W_MIN, min(W_MAX, round(iw * scale)))
                h = max(H_MIN, min(H_MAX, round(ih * scale)))
                self.var_w.set(w)
                self.var_h.set(h)
                self.var_x.set(max(X_MIN, min(X_MAX, (CANVAS_W - w) // 2)))
                self.var_y.set(max(Y_MIN, min(Y_MAX, (CANVAS_H - h) // 2)))
            else:
                self.var_x.set(0)
                self.var_y.set(0)
                self.var_w.set(CANVAS_W)
                self.var_h.set(CANVAS_H)
        elif preset == "full_fit":
            self.var_full_page.set(True)
            if self.src_image and self.var_keep_aspect.get():
                iw, ih = self.src_image.size
                scale = min(CANVAS_W / iw, CANVAS_H / ih)
                w, h = round(iw * scale), round(ih * scale)
                self.var_w.set(w)
                self.var_h.set(h)
                self.var_x.set((CANVAS_W - w) // 2)
                self.var_y.set((CANVAS_H - h) // 2)
            else:
                self.var_x.set(0)
                self.var_y.set(0)
                self.var_w.set(CANVAS_W)
                self.var_h.set(CANVAS_H)
        elif preset == "list_fill":
            pw = core.LIST_X1 - core.LIST_X0
            ph = core.LIST_Y1 - core.LIST_Y0
            if self.src_image and self.var_keep_aspect.get():
                iw, ih = self.src_image.size
                scale = min(pw / iw, ph / ih)
                w, h = round(iw * scale), round(ih * scale)
                self.var_w.set(w)
                self.var_h.set(h)
                self.var_x.set(core.LIST_X0 + (pw - w) // 2)
                self.var_y.set(core.LIST_Y0 + (ph - h) // 2)
            else:
                self.var_x.set(core.LIST_X0)
                self.var_y.set(core.LIST_Y0)
                self.var_w.set(pw)
                self.var_h.set(ph)
        elif preset == "br":
            w, h = self.var_w.get(), self.var_h.get()
            if self.var_full_page.get():
                self.var_x.set(max(X_MIN, min(X_MAX, CANVAS_W - w)))
                self.var_y.set(max(Y_MIN, min(Y_MAX, CANVAS_H - h)))
            else:
                self.var_x.set(max(core.LIST_X0, core.LIST_X1 - w - 12))
                self.var_y.set(max(core.LIST_Y0, core.LIST_Y1 - h - 8))
        self._refresh_preview()
        self._maybe_auto_sync()

    def _refresh_preview(self):
        comp = self.backdrop.copy()
        full_page = self.var_full_page.get()
        if self.src_image is not None:
            x, y = self.var_x.get(), self.var_y.get()
            w, h = max(1, self.var_w.get()), max(1, self.var_h.get())
            na = max(0.0, min(1.0, self.var_normal_alpha.get() / 100.0))
            sa = max(0.0, min(1.0, self.var_selected_alpha.get() / 100.0))

            scaled = self.src_image.resize((w, h), Image.Resampling.BILINEAR)
            layer = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
            layer.paste(scaled, (x, y))

            r, g, b, a = layer.split()
            a_norm = a.point(lambda v: int(v * na))
            a_sel = a.point(lambda v: int(v * sa))

            active_mask = self.full_mask if full_page else self.layers["pane_mask"]
            sel_mask = self.layers["sel_mask"]

            sel_layer = Image.merge("RGBA", (r, g, b, Image.composite(a_sel, Image.new("L", (CANVAS_W, CANVAS_H), 0), sel_mask)))
            inv_sel = sel_mask.point(lambda v: 255 - v)
            norm_mask = Image.composite(inv_sel, Image.new("L", (CANVAS_W, CANVAS_H), 0), active_mask)
            norm_layer = Image.merge("RGBA", (r, g, b, Image.composite(a_norm, Image.new("L", (CANVAS_W, CANVAS_H), 0), norm_mask)))

            comp = Image.alpha_composite(comp, norm_layer)
            comp = Image.alpha_composite(comp, sel_layer)

        # Composite fixed foreground (selected icons, red dividers, selected row text)
        fg_fixed = self.layers["fg_fixed_full"] if full_page else self.layers["fg_fixed_pane"]
        comp = Image.alpha_composite(comp, fg_fixed)

        # Composite 4 live-tinted unselected UI text/icon layers on top
        ui_cols = self._get_ui_colors()
        for key in ("cat_icon", "sub_icon", "title_text", "list_text"):
            comp = Image.alpha_composite(comp, _tint_mask(self.layers[key], ui_cols[key]))

        self.preview_tk = ImageTk.PhotoImage(comp)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.preview_tk)

        # Draw interactive placement rectangle & resize handle
        x, y, w, h = self.var_x.get(), self.var_y.get(), self.var_w.get(), self.var_h.get()
        self.canvas.create_rectangle(x, y, x + w, y + h, outline="#38bdf8", width=1, dash=(4, 3))
        hx = min(CANVAS_W, max(HANDLE_SIZE, x + w))
        hy = min(CANVAS_H, max(HANDLE_SIZE, y + h))
        self.canvas.create_rectangle(
            hx - HANDLE_SIZE, hy - HANDLE_SIZE, hx, hy,
            fill="#38bdf8", outline="#ffffff", width=1,
        )

    def _on_canvas_press(self, event):
        x, y, w, h = self.var_x.get(), self.var_y.get(), self.var_w.get(), self.var_h.get()
        hx = min(CANVAS_W, max(HANDLE_SIZE, x + w))
        hy = min(CANVAS_H, max(HANDLE_SIZE, y + h))
        if hx - HANDLE_SIZE - 4 <= event.x <= hx + 4 and hy - HANDLE_SIZE - 4 <= event.y <= hy + 4:
            self.drag_mode = "resize"
        elif x <= event.x <= x + w and y <= event.y <= y + h:
            self.drag_mode = "move"
        else:
            self.drag_mode = None
            return
        self.drag_start = (event.x, event.y)
        self.drag_orig = (x, y, w, h)

    def _on_canvas_drag(self, event):
        if not self.drag_mode:
            return
        dx = event.x - self.drag_start[0]
        dy = event.y - self.drag_start[1]
        ox, oy, ow, oh = self.drag_orig
        if self.drag_mode == "move":
            self.var_x.set(max(X_MIN, min(X_MAX, ox + dx)))
            self.var_y.set(max(Y_MIN, min(Y_MAX, oy + dy)))
        elif self.drag_mode == "resize":
            nw = max(W_MIN, min(W_MAX, ow + dx))
            if self.var_keep_aspect.get() and self.src_image:
                iw, ih = self.src_image.size
                nh = max(H_MIN, min(H_MAX, round(nw * ih / iw)))
            else:
                nh = max(H_MIN, min(H_MAX, oh + dy))
            self.var_w.set(nw)
            self.var_h.set(nh)
        self._refresh_preview()

    def _on_canvas_release(self, _event):
        if self.drag_mode:
            self.drag_mode = None
            self._maybe_auto_sync()

    def _maybe_auto_sync(self):
        if self.var_auto_sync.get() and self.engine_installed and not self.busy:
            if self.auto_sync_job:
                self.after_cancel(self.auto_sync_job)
            self.auto_sync_job = self.after(120, self.on_apply_live)

    def on_pick_image(self):
        path = filedialog.askopenfilename(
            title="选择要显示在 S5 菜单中的图片",
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.webp *.bmp"), ("所有文件", "*.*")],
        )
        if path:
            self.var_image.set(path)
            self._reload_source_image(update_aspect=True)

    def _run_bg(self, fn, on_done):
        self._set_busy(True)

        def worker():
            try:
                res = fn()
                self.after(0, lambda: self._finish_bg(on_done, res, None))
            except Exception as e:
                self.after(0, lambda err=e: self._finish_bg(on_done, None, err))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_bg(self, on_done, res, err):
        self._set_busy(False)
        if err is not None:
            self.var_progress_text.set("操作失败")
            messagebox.showerror("相机操作出错", str(err))
        else:
            on_done(res)

    def _progress_cb(self, done, total, msg):
        pct = 100.0 * done / max(1, total)
        self.after(0, lambda: (self.progress.config(value=pct), self.var_progress_text.set(f"{msg} {pct:.0f}%")))

    def on_refresh_status(self):
        if self.busy:
            return
        self.var_progress_text.set("读取相机状态...")

        def task():
            return core.get_status()

        def done(st):
            self.engine_installed = bool(st["installed"])
            ui_col = st.get("ui_colors") or {}
            col_tag = " · 自定义配色" if ui_col.get("any_active") else ""
            if st["installed"]:
                s = st["state"]
                c = st["config"]
                mode_txt = {0: "已暂停", 1: "运行中", 2: "卸载中"}.get(s["mode"], str(s["mode"]))
                scope_txt = "全菜单" if (c["flags"] & core.FLAG_FULL_PAGE) else "仅列表"
                tex_txt = f"{c['tex_w']}×{c['tex_h']}" if c["generation"] else "仅配色守护"
                self.var_status.set(
                    f"已连接 · 全屏引擎{mode_txt}({scope_txt}{col_tag}) · {tex_txt} · 绘制 {s['draws']} 次 · 错误 {s['error']}"
                )
            elif st.get("v2_installed"):
                self.var_status.set("已连接 · 检测到旧版 v2 引擎（点击「部署 / 热换图」或「应用配色」可一键升级支持热重启自动恢复）")
            elif st.get("v1_installed"):
                self.var_status.set("已连接 · 检测到旧版 v1 引擎（点击「部署 / 热换图」可一键平滑升级到全屏引擎）")
            elif st["other_hook_active"]:
                self.var_status.set("已连接 · 检测到其他测试探针（请先卸载旧探针或拔电池重启）")
            else:
                self.var_status.set(f"已连接 · 原厂菜单{col_tag}（未部署背景，可直接点击部署）")
            self.progress.config(value=0)
            self.var_progress_text.set("就绪")

        def worker():
            try:
                res = task()
                self.after(0, lambda: self._finish_bg(done, res, None))
            except Exception as e:
                self.after(0, lambda err=e: (
                    self._set_busy(False),
                    self.var_status.set(f"未连接 ({err})"),
                    self.var_progress_text.set("请确认相机处于 USB 服务模式"),
                ))

        self._set_busy(True)
        threading.Thread(target=worker, daemon=True).start()

    def on_deploy_or_swap(self):
        if self.busy:
            return
        self._save_current_config()
        try:
            asset = self._ensure_encoded()
        except Exception as e:
            messagebox.showerror("编码图片失败", str(e))
            return

        params = dict(
            asset=asset,
            x=self.var_x.get(),
            y=self.var_y.get(),
            disp_w=self.var_w.get(),
            disp_h=self.var_h.get(),
            normal_alpha=self.var_normal_alpha.get() / 100.0,
            selected_alpha=self.var_selected_alpha.get() / 100.0,
            quality=self.var_quality.get(),
            fill_tail=self.var_fill_tail.get(),
            full_page=self.var_full_page.get(),
            progress_cb=self._progress_cb,
        )
        ui_cols = self._get_ui_colors()

        def task():
            res = core.deploy_or_swap_image(**params)
            core.apply_ui_colors(ui_cols)
            return res

        def done(res):
            self.engine_installed = True
            self.progress.config(value=100)
            act = "全屏引擎部署完成" if res["action"] == "installed" else "热换图完成"
            self.var_progress_text.set(f"{act}！")
            self.on_refresh_status()

        self._run_bg(task, done)

    def on_apply_live(self):
        if self.busy:
            return
        self._save_current_config()
        self.var_progress_text.set("同步参数与配色...")
        params = dict(
            x=self.var_x.get(),
            y=self.var_y.get(),
            disp_w=self.var_w.get(),
            disp_h=self.var_h.get(),
            normal_alpha=self.var_normal_alpha.get() / 100.0,
            selected_alpha=self.var_selected_alpha.get() / 100.0,
            quality=self.var_quality.get(),
            fill_tail=self.var_fill_tail.get(),
            full_page=self.var_full_page.get(),
        )
        ui_cols = self._get_ui_colors()

        def task():
            st = core.apply_live_params(**params)
            core.apply_ui_colors(ui_cols)
            return st

        def done(_res):
            self.var_progress_text.set("位置/透明度/配色已实时生效 ✓")

        self._run_bg(task, done)

    def on_apply_colors(self):
        if self.busy:
            return
        self._save_current_config()
        self.var_progress_text.set("同步文字/图标配色...")
        ui_cols = self._get_ui_colors()

        def done(_res):
            self.var_progress_text.set("文字与图标配色已实时生效 ✓")
            self.on_refresh_status()

        self._run_bg(lambda: core.apply_ui_colors(ui_cols), done)

    def on_reset_colors(self):
        if self.busy:
            return
        for k, v in core.UI_COLOR_DEFAULTS.items():
            self.ui_color_vars[k].set(v)
        self._refresh_color_swatches()
        self._refresh_preview()
        self._save_current_config()
        self.var_progress_text.set("还原原厂文字/图标配色...")

        def done(_res):
            self.var_progress_text.set("已还原原厂配色 ✓")
            self.on_refresh_status()

        self._run_bg(core.reset_ui_colors, done)

    def on_toggle(self, enabled: bool):
        if self.busy:
            return
        self.var_progress_text.set("开启显示..." if enabled else "暂停隐藏...")
        self._run_bg(lambda: core.set_enabled(enabled), lambda _r: (self.var_progress_text.set("已切换 ✓"), self.on_refresh_status()))

    def on_uninstall(self):
        if self.busy:
            return
        if not messagebox.askyesno("确认安全卸载", "确认要释放相机纹理、还原自定义配色并完全恢复原厂菜单钩子吗？\n（请保持相机停在菜单界面）"):
            return

        def done(_res):
            self.engine_installed = False
            self.progress.config(value=100)
            self.var_progress_text.set("已安全卸载并恢复原厂 ✓")
            self.on_refresh_status()

        self._run_bg(lambda: core.uninstall(progress_cb=self._progress_cb), done)

    def on_save_preset(self):
        self._save_current_config()
        presets = json.loads(PRESETS_FILE.read_text(encoding="utf-8")) if PRESETS_FILE.exists() else {}
        win = tk.Toplevel(self)
        win.title("保存预设")
        win.resizable(False, False)
        ttk.Label(win, text="预设名称:").pack(padx=12, pady=(10, 4), anchor="w")
        v = tk.StringVar(value=Path(self.var_image.get()).stem or "默认预设")
        ttk.Entry(win, textvariable=v, width=26).pack(padx=12, pady=4)

        def save():
            name = v.get().strip()
            if not name:
                return
            presets[name] = json.loads(LAST_CONFIG_FILE.read_text(encoding="utf-8"))
            PRESETS_FILE.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
            win.destroy()
            self.var_progress_text.set(f"已保存预设: {name}")

        ttk.Button(win, text="保存", command=save).pack(pady=(6, 10))

    def on_load_preset(self):
        if not PRESETS_FILE.exists():
            messagebox.showinfo("提示", "还没有保存过预设。")
            return
        presets = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
        if not presets:
            messagebox.showinfo("提示", "预设列表为空。")
            return
        win = tk.Toplevel(self)
        win.title("读取预设")
        win.resizable(False, False)
        lb = tk.Listbox(win, width=30, height=10)
        for name in presets:
            lb.insert("end", name)
        lb.pack(padx=12, pady=10)

        def apply_sel():
            sel = lb.curselection()
            if not sel:
                return
            name = lb.get(sel[0])
            d = presets[name]
            LAST_CONFIG_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
            self._load_saved_config()
            self._refresh_color_swatches()
            self._reload_source_image(update_aspect=False)
            self._refresh_preview()
            win.destroy()
            self.var_progress_text.set(f"已载入预设: {name}（点部署或同步生效）")

        ttk.Button(win, text="载入选中预设", command=apply_sel).pack(pady=(0, 10))


if __name__ == "__main__":
    app = MenuBgApp()
    app.mainloop()

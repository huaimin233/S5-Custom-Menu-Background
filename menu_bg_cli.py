"""CLI entrypoint and end-to-end verifier for the standalone DC-S5 menu background tool."""
import argparse
import json
from pathlib import Path
import time

import menu_bg_core as core
import menu_bg_gui as gui


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_dep = sub.add_parser("deploy")
    p_dep.add_argument("--image", required=True, help="Path to PNG/JPG/WEBP/BMP background image")
    p_dep.add_argument("--tex-size", type=int, default=192)
    p_dep.add_argument("--colors", type=int, default=160)
    p_dep.add_argument("--x", type=int, default=0)
    p_dep.add_argument("--y", type=int, default=0)
    p_dep.add_argument("--w", type=int, default=720)
    p_dep.add_argument("--h", type=int, default=480)
    p_dep.add_argument("--opacity", type=float, default=0.50)
    p_dep.add_argument("--selected-opacity", type=float, default=0.35)
    p_dep.add_argument("--list-only", action="store_true", help="Clip to right-hand list pane only")
    p_dep.add_argument("--no-trim", action="store_true")
    p_dep.add_argument("--test-live", action="store_true")

    p_col = sub.add_parser("colors", help="Set or reset unselected menu UI text/icon colors")
    p_col.add_argument("--cat", help="Left category bar unselected icon color (#RRGGBB)")
    p_col.add_argument("--sub", help="Second sub-tab bar unselected icon color (#RRGGBB)")
    p_col.add_argument("--title", help="Top title bar text/icon/page color (#RRGGBB)")
    p_col.add_argument("--list", dest="list_text", help="Right list normal text/icon color (#RRGGBB)")
    p_col.add_argument("--reset", action="store_true", help="Restore factory colors")

    sub.add_parser("uninstall")
    args = parser.parse_args()

    if args.cmd == "status":
        print(json.dumps(core.get_status(), indent=2, default=str))
        return
    if args.cmd == "uninstall":
        print(core.uninstall())
        return
    if args.cmd == "colors":
        if args.reset:
            print(json.dumps(core.reset_ui_colors(), indent=2))
            return
        updates = {}
        if args.cat:
            updates["cat_icon"] = args.cat
        if args.sub:
            updates["sub_icon"] = args.sub
        if args.title:
            updates["title_text"] = args.title
        if args.list_text:
            updates["list_text"] = args.list_text
        if not updates:
            print(json.dumps(core.read_ui_colors(), indent=2))
            return
        t0 = time.monotonic()
        res = core.apply_ui_colors(updates)
        print(f"Applied UI colors in {(time.monotonic()-t0)*1000:.0f} ms:")
        print(json.dumps(res, indent=2))
        return

    full_page = not args.list_only

    # Verify GUI layers build cleanly
    layers = gui.build_backdrop_layers(gui.BACKDROP_IMG)
    print("GUI backdrop layers OK:", {k: v.size for k, v in layers.items()}, flush=True)

    img = core.prepare_source_image(args.image, auto_trim=not args.no_trim)
    asset = core.encode_image_asset(img, max_dim=args.tex_size, colors=args.colors)
    print(f"Encoded {asset['tex_w']}x{asset['tex_h']} ({asset['colors_used']} colors): "
          f"enc={asset['encoded_size']}B, total={len(asset['blob'])}B ({len(asset['blob'])/1024:.1f}KB), "
          f"est={asset['est_seconds']:.1f}s", flush=True)

    last_pct = [-1]

    def prog(done, total, msg):
        pct = int(done * 100 / max(1, total))
        if pct >= last_pct[0] + 10 or pct == 100:
            last_pct[0] = pct
            print(f"[{pct:3d}%] {msg}", flush=True)

    t0 = time.monotonic()
    res = core.deploy_or_swap_image(
        asset=asset,
        x=args.x, y=args.y, disp_w=args.w, disp_h=args.h,
        normal_alpha=args.opacity, selected_alpha=args.selected_opacity,
        quality=0, fill_tail=True, full_page=full_page, progress_cb=prog,
    )
    print(f"Deploy result ({time.monotonic()-t0:.1f}s):", res, flush=True)

    if args.test_live:
        t1 = time.monotonic()
        st = core.apply_live_params(
            x=args.x, y=args.y, disp_w=args.w, disp_h=args.h,
            normal_alpha=args.opacity, selected_alpha=args.selected_opacity,
            quality=0, fill_tail=True, full_page=full_page,
        )
        print(f"Live-tune round-trip: {(time.monotonic()-t1)*1000:.0f} ms, state={st}", flush=True)

    # Preserve existing UI colors in last_config.json if present
    prev = {}
    if gui.LAST_CONFIG_FILE.exists():
        try:
            prev = json.loads(gui.LAST_CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    cfg_out = {
        "image": str(Path(args.image).resolve()),
        "auto_trim": not args.no_trim,
        "remove_white": False,
        "keep_aspect": False,
        "fill_tail": True,
        "full_page": full_page,
        "x": args.x,
        "y": args.y,
        "w": args.w,
        "h": args.h,
        "normal_alpha": round(args.opacity * 100.0, 1),
        "selected_alpha": round(args.selected_opacity * 100.0, 1),
        "tex_size": args.tex_size,
        "colors": args.colors,
        "quality": 0,
        "ui_colors": prev.get("ui_colors", dict(core.UI_COLOR_DEFAULTS)),
    }
    gui.LAST_CONFIG_FILE.write_text(json.dumps(cfg_out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Saved last_config.json OK", flush=True)


if __name__ == "__main__":
    main()

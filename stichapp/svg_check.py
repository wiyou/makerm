#!/usr/bin/env python3
"""Pre-flight check for svg2stitch.

Inspects an SVG, tells you what svg2stitch would do with it, flags problems,
recommends settings, and can write a cleaned SVG and a before/after picture.
Nothing is stitched and no stitch file is written unless you pass --run.

Usage:
    .venv/bin/python svg_check.py samples/auspice_nice.svg
    .venv/bin/python svg_check.py art.svg --hoop-mm 100x100 --write-clean clean.svg --preview check.png
    .venv/bin/python svg_check.py art.svg --colors 4 --min-area-mm2 5     # what-if
    .venv/bin/python svg_check.py art.svg --run                          # check, then stitch

Any option you pass overrides the recommendation, and the report is recomputed
with it, so you can try settings before committing to them.
"""
import argparse
import math
import os
import sys
import xml.etree.ElementTree as ET
from argparse import Namespace

import numpy as np
import pyembroidery

import svg2stitch as s2s

UM = s2s.UNITS_PER_MM
DEFAULT_WIDTH_MM = 80.0
THIN_MM = 0.8  # strips thinner than this stitch poorly
MAX_SHAPES = 150  # more filled shapes than this means lots of trims and colour layering
MIN_AREA_CANDIDATES = [0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 12.0]
UNSUPPORTED = {
    "linearGradient": "gradients are not stitched (each shape gets one flat colour)",
    "radialGradient": "gradients are not stitched (each shape gets one flat colour)",
    "pattern": "pattern fills are not supported",
    "clipPath": "clip paths are ignored, so clipped artwork will spill out",
    "mask": "masks are ignored",
    "filter": "filters/effects are ignored",
    "image": "embedded bitmaps are ignored",
    "text": "text is not converted; convert it to paths first",
    "use": "<use> references are not followed; ungroup/unlink clones",
}


# --------------------------------------------------------------------------
def scan_features(svg_file):
    found = {}
    for el in ET.parse(svg_file).getroot().iter():
        tag = el.tag.split("}")[-1]
        if tag in UNSUPPORTED:
            found[tag] = found.get(tag, 0) + 1
    return found


def hexc(c):
    return "#%02X%02X%02X" % tuple(int(v) for v in c)


def bbox_of(shape):
    b = [sp.bbox() for sp in shape["subpaths"]]
    return (min(v[0] for v in b), max(v[1] for v in b),
            min(v[2] for v in b), max(v[3] for v in b))


def union_box(boxes):
    return (min(b[0] for b in boxes), max(b[1] for b in boxes),
            min(b[2] for b in boxes), max(b[3] for b in boxes))


def suggest_colors(colors, weights, tol=60.0, min_share=0.03, cap=6):
    """Greedy merge of near colours; count the clusters that matter."""
    order = np.argsort(-np.asarray(weights))
    centers, cw = [], []
    for i in order:
        c = np.array(colors[i], float)
        for k, ctr in enumerate(centers):
            if np.linalg.norm(c - ctr) < tol:
                cw[k] += weights[i]
                break
        else:
            centers.append(c)
            cw.append(weights[i])
    total = float(sum(cw)) or 1.0
    keep = [k for k in range(len(centers)) if cw[k] / total >= min_share]
    return max(1, min(cap, len(keep))), len(centers)


# --------------------------------------------------------------------------
def analyze(path, a):
    r = {"file": path, "warnings": [], "info": [], "fixes": []}
    r["size_kb"] = os.path.getsize(path) / 1024
    r["features"] = scan_features(path)
    shapes = s2s.load_shapes(path)
    if not shapes:
        raise s2s.InputError("No usable paths/shapes found in the SVG.")
    r["n_shapes"] = len(shapes)
    boxes = [bbox_of(s) for s in shapes]
    gbox = union_box(boxes)

    # ---- background -------------------------------------------------
    bg = None
    if len(shapes) > 1:
        b = boxes[0]
        if (b[1] - b[0]) >= 0.95 * (gbox[1] - gbox[0]) and (b[3] - b[2]) >= 0.95 * (gbox[3] - gbox[2]):
            bg = shapes[0]
    r["background"] = bg
    keep_bg = a.keep_background
    use = shapes[1:] if (bg is not None and not keep_bg) else shapes
    ubox = union_box([bbox_of(s) for s in use])
    w_svg, h_svg = ubox[1] - ubox[0], ubox[3] - ubox[2]
    if w_svg <= 0:
        raise s2s.InputError("Artwork has zero width.")
    aspect = h_svg / w_svg  # height per unit width
    r["aspect"] = aspect

    # ---- width (hoop-aware) ----------------------------------------------------
    width = a.width_mm
    if width is None:
        width = DEFAULT_WIDTH_MM
        if a.hoop:
            hw, hh = a.hoop
            fit = min(hw, hh / aspect) * 0.95  # keep a 5% margin inside the hoop
            width = min(width, math.floor(fit * 10) / 10)
    r["width_mm"] = width
    r["height_mm"] = width * aspect
    if a.hoop:
        hw, hh = a.hoop
        if width > hw + 1e-6 or r["height_mm"] > hh + 1e-6:
            r["warnings"].append(
                f"Design is {width:.0f} x {r['height_mm']:.0f} mm but the hoop is {hw:.0f} x {hh:.0f} mm.")
            r["fixes"].append(f"--width-mm {math.floor(min(hw, hh / aspect) * 0.95 * 10) / 10}")

    # ---- per-shape geometry at that width -----------------------------
    scale = width * UM / w_svg
    centre = np.array([(ubox[0] + ubox[1]) / 2, (ubox[2] + ubox[3]) / 2])
    step = 0.5 * UM / scale
    recs = []
    for s in use:
        polys = [(s2s.sample_subpath(sp, step) - centre) * scale for sp in s["subpaths"]]
        area = sum(s2s.poly_area(p) for p in polys) / UM ** 2
        perim = sum(float(np.hypot(*np.diff(p, axis=0).T).sum()) for p in polys) / UM
        color = s["fill"] or s["stroke"]
        recs.append({"polys": polys, "area": area, "perim": perim, "color": color,
                     "has_fill": bool(s["fill"]), "thick": (2 * area / perim) if perim else 0.0})
    r["recs"] = recs
    r["bg_polys"] = None
    if bg is not None:
        r["bg_polys"] = [(s2s.sample_subpath(sp, step) - centre) * scale for sp in bg["subpaths"]]
        c = bg["fill"] or bg["stroke"]
        r["bg_color"] = c
        if c and s2s.luminance(c) < 225:
            r["warnings"].append(
                f"The first shape covers the whole artwork and is {hexc(c)} (not near-white). "
                "It is treated as a background and dropped.")
            r["fixes"].append("--keep-background   (if that shape is part of your design)")
        elif keep_bg:
            r["info"].append("Background kept (--keep-background).")
        else:
            r["info"].append(f"Full-page background shape ({hexc(c) if c else 'no colour'}) "
                             "will be dropped.")

    # ---- near-white --------------------------------------------------------------
    total_area = sum(x["area"] for x in recs if x["has_fill"]) or 1e-9
    white = [x for x in recs if x["color"] and s2s.luminance(x["color"]) >= 225]
    white_share = sum(x["area"] for x in white if x["has_fill"]) / total_area
    white_ids = {id(x) for x in white}
    r["n_white"], r["white_share"] = len(white), white_share
    if a.drop_white is None:
        drop_white = bool(white) and white_share >= 0.02
    else:
        drop_white = a.drop_white
    if white and drop_white:
        r["info"].append(f"{len(white)} near-white shapes ({white_share:.0%} of area) will be left as "
                         "bare fabric. Use white fabric, or pass --no-drop-white.")
    elif white:
        r["warnings"].append(f"{len(white)} near-white shapes will be stitched in white thread.")
    r["drop_white"] = drop_white
    pool = [x for x in recs if not (drop_white and id(x) in white_ids)]

    # ---- fill or outline --------------------------------------------------------
    n_filled = sum(1 for x in pool if x["has_fill"])
    fill = (n_filled > 0) if a.fill is None else a.fill
    r["fill"] = fill

    # ---- min-area (specks) -------------------------------------------------------
    cand_rows = []
    fa = sum(x["area"] for x in pool if x["has_fill"]) or 1e-9
    for c in MIN_AREA_CANDIDATES:
        kept = [x for x in pool if not (x["has_fill"] and x["area"] < c)]
        dropped_share = sum(x["area"] for x in pool if x["has_fill"] and x["area"] < c) / fa
        cand_rows.append((c, len(kept), dropped_share))
    if a.min_area_mm2 is not None:
        min_area = a.min_area_mm2
    elif not fill:
        min_area = 0.0
    else:
        # Auto-traced art stacks small shapes on big ones, so "area lost" overstates the
        # damage. Pick by shape budget instead: the smallest threshold >= 1 mm² that
        # leaves at most MAX_SHAPES shapes; else fall back to 5 mm².
        min_area = 5.0
        for c, kept, share in cand_rows:
            if c >= 1.0 and kept <= MAX_SHAPES:
                min_area = c
                break
    r["min_area"], r["min_area_table"] = min_area, cand_rows
    pool = [x for x in pool if not (fill and x["has_fill"] and x["area"] < min_area)]
    r["n_kept"] = len(pool)
    if not pool:
        raise s2s.InputError("Nothing left to stitch with these settings.")

    # ---- colours ------------------------------------------------------------------
    uniq = {}
    for x in pool:
        uniq[x["color"]] = uniq.get(x["color"], 0.0) + max(x["area"], 1e-6)
    r["n_colors_in"] = len(uniq)
    k_sug, clusters = suggest_colors(list(uniq), list(uniq.values()))
    r["colors_suggested"], r["n_clusters"] = k_sug, clusters
    colors = k_sug if a.colors is None else a.colors
    r["colors"] = colors
    if colors and len(uniq) > colors:
        r["info"].append(f"{len(uniq)} distinct colours will be merged into {colors} thread colour(s). "
                         f"I found {clusters} colour group(s); groups under 3% of the area are merged "
                         f"into the main one(s). Pass --colors N to keep more.")
    if colors == 0 and len(uniq) > 8:
        r["warnings"].append(f"{len(uniq)} thread colours means {len(uniq) - 1} manual colour changes.")
        r["fixes"].append(f"--colors {k_sug}")

    # ---- thin detail ----------------------------------------------------------------
    filled_pool = [x for x in pool if x["has_fill"]]
    thin = [x for x in filled_pool if 0 < x["thick"] < THIN_MM]
    r["n_thin"] = len(thin)
    thin_share = sum(x["area"] for x in thin) / (sum(x["area"] for x in filled_pool) or 1e-9)
    if fill and thin_share > 0.15:
        r["warnings"].append(
            f"{len(thin)} of {len(filled_pool)} filled shapes ({thin_share:.0%} of the stitched area) are "
            f"thinner than {THIN_MM} mm at this size and will stitch roughly.")
        r["fixes"].append("make the design larger (--width-mm), or simplify/remove the fine detail")

    # ---- file size / features -----------------------------------------------------
    max_kb = a.max_kb
    r["max_kb"] = max_kb
    if r["size_kb"] > max_kb:
        need = int(math.ceil(r["size_kb"] / 50.0) * 50)
        r["warnings"].append(f"File is {r['size_kb']:.0f} KB; svg2stitch's default limit is {max_kb:.0f} KB.")
        r["fixes"].append(f"--max-kb {need}")
        r["max_kb"] = max(max_kb, need)
    for tag, n in r["features"].items():
        if n:
            r["warnings"].append(f"<{tag}> x{n}: {UNSUPPORTED[tag]}.")
    if r["n_shapes"] > 400:
        r["info"].append(f"{r['n_shapes']} shapes: this looks like an auto-traced image. Re-tracing with "
                         "fewer colours (3-4), a higher speckle filter and cutout mode gives cleaner results.")

    # ---- final option set (what svg2stitch will actually receive) --------------------
    base = s2s.make_parser().parse_args([path])
    base.width_mm = width
    base.fill = fill
    base.colors = colors
    base.min_area_mm2 = min_area
    base.drop_white = drop_white
    base.keep_background = keep_bg
    base.max_kb = r["max_kb"]
    r["opts"] = base
    return r, shapes


def command_for(r, prog="svg2stitch.py", file=None):
    o = r["opts"]
    parts = [".venv/bin/python", prog, file or r["file"]]
    if o.fill:
        parts.append("--fill")
    parts += ["--width-mm", f"{o.width_mm:g}", "--colors", str(o.colors)]
    if o.fill:
        parts += ["--min-area-mm2", f"{o.min_area_mm2:g}"]
    if o.drop_white:
        parts.append("--drop-white")
    if o.keep_background:
        parts.append("--keep-background")
    if o.max_kb > s2s.MAX_KB_DEFAULT:
        parts += ["--max-kb", f"{o.max_kb:g}"]
    return " ".join(parts)


# --------------------------------------------------------------------------
def dry_run(shapes, o):
    pat, threads, notes = s2s.build_pattern(shapes, o)
    n = j = t = cc = 0
    for _, _, cmd in pat.stitches:
        c = cmd & 0xFF
        n += c == pyembroidery.STITCH
        j += c == pyembroidery.JUMP
        t += c == pyembroidery.TRIM
        cc += c == pyembroidery.COLOR_CHANGE
    b = pat.bounds()
    return {"notes": notes, "stitches": n, "jumps": j, "trims": t, "color_changes": cc, "threads": threads,
            "w": (b[2] - b[0]) / UM, "h": (b[3] - b[1]) / UM}


def rdp(pts, eps):
    """Douglas-Peucker polyline simplification (iterative)."""
    n = len(pts)
    if n < 3:
        return pts
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = pts[i], pts[j]
        ab = b - a
        L = np.hypot(*ab)
        seg = pts[i + 1:j]
        d = (np.hypot(*(seg - a).T) if L == 0
             else np.abs(ab[0] * (seg[:, 1] - a[1]) - ab[1] * (seg[:, 0] - a[0])) / L)
        k = int(np.argmax(d))
        if d[k] > eps:
            m = i + 1 + k
            keep[m] = True
            stack += [(i, m), (m, j)]
    return pts[keep]


def write_clean_svg(shapes, o, out_path):
    items, palette, order, _, _ = s2s.prepare_items(shapes, o)
    allp = np.vstack([p for it in items for p in it["polys"]])
    x0, y0 = allp.min(axis=0)
    x1, y1 = allp.max(axis=0)
    rank = {t: i for i, t in enumerate(order)}
    lines = []
    for it in sorted(items, key=lambda i: rank[i["thread"]]):  # stitch order, light first
        col = hexc(palette[it["thread"]])
        d = " ".join("M" + " L".join(f"{x:.0f} {y:.0f}" for x, y in rdp(p, 0.4)) +
                     (" Z" if it["filled"] else "") for p in it["polys"])
        if it["filled"]:
            lines.append(f'<path d="{d}" fill="{col}" fill-rule="evenodd"/>')
        else:
            lines.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="3"/>')
    w, h = x1 - x0, y1 - y0
    svg = (f'<?xml version="1.0" encoding="UTF-8"?>\n'
           f'<!-- cleaned by svg_check.py; units are 0.1 mm -->\n'
           f'<svg xmlns="http://www.w3.org/2000/svg" width="{w / UM:.1f}mm" height="{h / UM:.1f}mm" '
           f'viewBox="{x0:.0f} {y0:.0f} {w:.0f} {h:.0f}">\n' + "\n".join(lines) + "\n</svg>\n")
    with open(out_path, "w") as f:
        f.write(svg)
    return len(items), os.path.getsize(out_path) / 1024, (w / UM, h / UM)


def write_preview(r, shapes, o, png_path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MPath

    def signed_area(p):
        return 0.5 * (np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1)))

    def evenodd_orient(polys):
        """matplotlib fills non-zero; flip nested rings so holes really are holes."""
        out = []
        for k, p in enumerate(polys):
            others = [q for m, q in enumerate(polys) if m != k]
            depth = int(sum(s2s._inside_evenodd([q], p[:1])[0] for q in others)) if others else 0
            want_ccw = depth % 2 == 0
            out.append(p if (signed_area(p) > 0) == want_ccw else p[::-1])
        return out

    def patch(polys, color, filled=True):
        verts, codes = [], []
        for p in (evenodd_orient(polys) if filled else polys):
            verts.extend(p.tolist())
            codes += [MPath.MOVETO] + [MPath.LINETO] * (len(p) - 1)
        c = tuple(v / 255 for v in color)
        if filled:
            return PathPatch(MPath(verts, codes), fc=c, ec="none", lw=0)
        return PathPatch(MPath(verts, codes), fc="none", ec=c, lw=0.8)

    items, palette, order, _, _ = s2s.prepare_items(shapes, o)
    rank = {t: i for i, t in enumerate(order)}
    fig, axes = plt.subplots(1, 2, figsize=(13, 7), dpi=110)
    panels = [("Original (all shapes)", None), ("What will be stitched", items)]
    for ax, (title, its) in zip(axes, panels):
        ax.set_facecolor("#c9c9c9")
        if its is None:
            if r["bg_polys"] is not None and not o.keep_background:
                ax.add_patch(patch(r["bg_polys"], r["bg_color"] or (255, 255, 255)))
            for x in r["recs"]:
                if x["color"]:
                    ax.add_patch(patch(x["polys"], x["color"], x["has_fill"]))
        else:
            for it in sorted(its, key=lambda i: rank[i["thread"]]):
                ax.add_patch(patch(it["polys"], palette[it["thread"]], it["filled"]))
        w, h = r["width_mm"] * UM, r["height_mm"] * UM
        ax.set_xlim(-w * 0.55, w * 0.55)
        ax.set_ylim(h * 0.55, -h * 0.55)
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=11)
        ax.set_xticks([])
        ax.set_yticks([])
    fig.tight_layout()
    fig.savefig(png_path)
    plt.close(fig)


# --------------------------------------------------------------------------
def report(r, dry):
    o = r["opts"]
    line = "-" * 64
    print(line)
    print(f"File       : {r['file']}")
    print(f"Size       : {r['size_kb']:.0f} KB   Shapes: {r['n_shapes']}   "
          f"Colours in file: {r['n_colors_in']} (after filters)")
    print(f"Design     : {r['width_mm']:.0f} x {r['height_mm']:.0f} mm at --width-mm {o.width_mm:g}")
    print(line)
    print("WHAT svg2stitch WILL DO WITH THIS FILE")
    print(f"  - Drop full-page background : {'yes' if r['background'] is not None and not o.keep_background else 'no'}")
    print(f"  - Drop near-white shapes    : {'yes' if o.drop_white else 'no'}"
          f"  ({r['n_white']} found)")
    if o.fill:
        print(f"  - Drop specks < {o.min_area_mm2:g} mm²      : kept {r['n_kept']} shapes")
    print(f"  - Thread colours            : {o.colors or 'all'}"
          f"  (suggested {r['colors_suggested']}; {r['n_clusters']} distinct colour groups)")
    print(f"  - Fill shapes               : {'yes' if o.fill else 'outlines only'}")
    if dry:
        print(f"  => about {dry['stitches']:,} stitches, {dry['jumps']:,} jumps, {dry['trims']:,} trims, "
              f"{dry['color_changes']} colour change(s), {dry['w']:.0f} x {dry['h']:.0f} mm")
        for i, c in enumerate(dry["threads"], 1):
            print(f"     thread {i}: {hexc(c)}")
        for n in dry["notes"]:
            if n.startswith("cut "):
                print(f"  - {n}")
    if o.fill and r["min_area_table"]:
        print("\n  --min-area-mm2 guide (shapes kept / area of dropped shapes; in traced art the")
        print("  small ones usually sit on top of bigger shapes, so that area is mostly still covered):")
        print("   " + "   ".join(f"{c:g}: {k} / {s:.1%}" for c, k, s in r["min_area_table"]))
    print(line)
    if r["warnings"]:
        print("THINGS TO LOOK AT")
        for w in r["warnings"]:
            print(f"  ! {w}")
    for i in r["info"]:
        print(f"  i {i}")
    if r["fixes"]:
        print("\nSUGGESTED FIXES")
        for f in r["fixes"]:
            print(f"  -> {f}")
    print(line)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", help="path to the .svg to check")
    ap.add_argument("--hoop-mm", metavar="WxH", help="your hoop/embroidery area in mm, e.g. 100x100")
    ap.add_argument("--width-mm", type=float, help="override the design width (mm)")
    ap.add_argument("--colors", type=int, help="override max thread colours (0 = keep all)")
    ap.add_argument("--min-area-mm2", type=float, help="override the speck threshold (mm²)")
    ap.add_argument("--drop-white", dest="drop_white", action="store_true", default=None)
    ap.add_argument("--no-drop-white", dest="drop_white", action="store_false")
    ap.add_argument("--fill", dest="fill", action="store_true", default=None)
    ap.add_argument("--no-fill", dest="fill", action="store_false")
    ap.add_argument("--keep-background", action="store_true")
    ap.add_argument("--max-kb", type=float, default=s2s.MAX_KB_DEFAULT)
    ap.add_argument("--write-clean", metavar="OUT.svg",
                    help="write a simplified SVG with these settings already applied")
    ap.add_argument("--preview", metavar="OUT.png", help="write a before/after picture")
    ap.add_argument("--run", action="store_true",
                    help="after the report, run svg2stitch with the recommended settings")
    ap.add_argument("--no-dry-run", action="store_true",
                    help="skip the stitch-count estimate (faster on huge files)")
    a = ap.parse_args(argv)

    a.hoop = None
    if a.hoop_mm:
        try:
            w, h = a.hoop_mm.lower().split("x")
            a.hoop = (float(w), float(h))
        except ValueError:
            print("Error: --hoop-mm must look like 100x100", file=sys.stderr)
            return 1

    try:
        s2s.validate_input(a.image, max_kb=float("inf"))
        r, shapes = analyze(a.image, a)
        dry = None if a.no_dry_run else dry_run(shapes, r["opts"])
    except s2s.InputError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    report(r, dry)
    if dry and dry["stitches"] > 20000:
        print(f"  ! {dry['stitches']:,} stitches is a lot; consider a smaller --width-mm, fewer "
              "--colors, or a higher --min-area-mm2.")
    if dry and dry["color_changes"] + 1 > 6:
        print(f"  ! {dry['color_changes'] + 1} thread colours: each needs a manual change on the XL-6000.")

    clean_path = None
    if a.write_clean:
        n, kb, (cw, ch) = write_clean_svg(shapes, r["opts"], a.write_clean)
        clean_path = a.write_clean
        print(f"Cleaned SVG : {a.write_clean}  ({n} shapes, {kb:.0f} KB, {cw:.0f} x {ch:.0f} mm)")
    if a.preview:
        write_preview(r, shapes, r["opts"], a.preview)
        print(f"Before/after: {a.preview}")

    print("\nRECOMMENDED COMMAND")
    print("  " + command_for(r))
    if clean_path:
        o = r["opts"]
        extra = " --fill" if o.fill else ""
        kb_flag = f" --max-kb {max(o.max_kb, 500):g}" if os.path.getsize(clean_path) / 1024 > s2s.MAX_KB_DEFAULT else ""
        print("  or, from the cleaned SVG (settings already baked in):")
        print(f"  .venv/bin/python svg2stitch.py {clean_path}{extra} --colors 0 --keep-background "
              f"--min-area-mm2 0 --width-mm {o.width_mm:g}{kb_flag}")

    if a.run:
        print("\nRunning svg2stitch...\n")
        o = r["opts"]
        args = [a.image, "--width-mm", f"{o.width_mm:g}", "--colors", str(o.colors),
                "--min-area-mm2", f"{o.min_area_mm2:g}", "--max-kb", f"{o.max_kb:g}"]
        if o.fill:
            args.append("--fill")
        if o.drop_white:
            args.append("--drop-white")
        if o.keep_background:
            args.append("--keep-background")
        return s2s.main(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

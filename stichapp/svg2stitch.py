#!/usr/bin/env python3
"""Convert an SVG into an embroidery stitch file plus a PNG preview.

A command-line version of sanjithudupa/Embroidery-Digitizer (backend only,
no Flask/React), tuned for the Singer Quantum XL-6000 (reads .DST / .XXX).

Usage:
    .venv/bin/python svg2stitch.py logo.svg --fill
    .venv/bin/python svg2stitch.py traced.svg --fill --colors 5 --width-mm 70

Outputs (in ./output by default):
    <name>.dst (or .xxx)   stitch file for the machine
    <name>_preview.png     render of what is actually inside that file

Handles: <path>, rect, circle, ellipse, line, polyline, polygon; element and
group `transform`s; fill colours (reduced to --colors thread colours).
"""
import argparse
import math
import os
import re
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pyembroidery
from svgpathtools import Line, Path, parse_path
from svgpathtools.parser import parse_transform
from svgpathtools.path import transform as transform_path

UNITS_PER_MM = 10  # pyembroidery works in 0.1 mm units
MAX_KB_DEFAULT = 256  # same 0.25 MB limit as the original web app
# Writable embroidery formats (pyembroidery). The XL-6000 is documented to read dst/xxx.
FORMATS = {
    "dst": "Tajima - the universal industrial format; no colours stored (default)",
    "xxx": "Singer / Compucon",
    "pes": "Brother / Babylock / Deco (stores colours)",
    "pec": "Brother (older, small format)",
    "exp": "Melco / Bernina (no colours stored)",
    "jef": "Janome / Elna (stores colours)",
    "vp3": "Pfaff / Husqvarna Viking (stores colours)",
    "u01": "Barudan",
    "tbf": "Tajima Barudan",
}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp"}
NAMED = {"black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
         "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
         "gray": (128, 128, 128), "grey": (128, 128, 128), "orange": (255, 165, 0)}


class InputError(Exception):
    pass


# --------------------------------------------------------------------------
# Input validation (mirrors the web app: SVG only, size-capped)
# --------------------------------------------------------------------------
def validate_input(path, max_kb):
    if not os.path.isfile(path):
        raise InputError(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext in RASTER_EXTS:
        raise InputError(
            f"{ext} is a bitmap. Like the original app, this tool only accepts "
            "SVG (vector) files. Trace the image to SVG first (Inkscape: "
            "Path > Trace Bitmap) and pass the .svg."
        )
    if ext != ".svg":
        raise InputError(f"Unsupported file type '{ext}'. Only .svg is accepted.")
    size_kb = os.path.getsize(path) / 1024
    if size_kb > max_kb:
        raise InputError(
            f"{os.path.basename(path)} is {size_kb:.0f} KB; limit is {max_kb:.0f} KB "
            "(simplify the SVG, or raise --max-kb)."
        )
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise InputError(f"Not valid XML/SVG: {e}")
    if not root.tag.lower().endswith("svg"):
        raise InputError("Root element is not <svg>.")


# --------------------------------------------------------------------------
# SVG loading: transforms + colours
# --------------------------------------------------------------------------
def parse_color(s):
    """'#rgb' / '#rrggbb' / 'rgb(r,g,b)' / a few names -> (r,g,b), or None."""
    if not s:
        return None
    s = s.strip().lower()
    if s in ("none", "transparent"):
        return None
    if s in NAMED:
        return NAMED[s]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", s)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", s)
    if m:
        return tuple(min(255, int(v)) for v in m.groups())
    return None


def _style(el):
    out = {}
    for item in (el.get("style") or "").split(";"):
        if ":" in item:
            k, v = item.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _prop(el, name, inherited):
    st = _style(el)
    if name in st:
        return st[name]
    if el.get(name) is not None:
        return el.get(name)
    return inherited


def _num(el, name, default=0.0):
    v = el.get(name)
    if v is None:
        return default
    m = re.match(r"\s*(-?[\d.]+(?:e-?\d+)?)", v)
    return float(m.group(1)) if m else default


def element_to_path(el, tag):
    """Convert a basic SVG element into a svgpathtools Path (or None)."""
    if tag == "path":
        d = el.get("d")
        return parse_path(d) if d else None
    if tag == "rect":
        x, y, w, h = (_num(el, k) for k in ("x", "y", "width", "height"))
        if w <= 0 or h <= 0:
            return None
        return parse_path(f"M{x} {y} h{w} v{h} h{-w} Z")
    if tag in ("circle", "ellipse"):
        cx, cy = _num(el, "cx"), _num(el, "cy")
        rx = _num(el, "r") if tag == "circle" else _num(el, "rx")
        ry = rx if tag == "circle" else _num(el, "ry")
        if rx <= 0 or ry <= 0:
            return None
        return parse_path(f"M{cx - rx} {cy} a{rx} {ry} 0 1 0 {2 * rx} 0 "
                          f"a{rx} {ry} 0 1 0 {-2 * rx} 0 Z")
    if tag in ("polygon", "polyline"):
        nums = [float(v) for v in re.findall(r"-?[\d.]+(?:e-?\d+)?", el.get("points", ""))]
        pts = list(zip(nums[0::2], nums[1::2]))
        if len(pts) < 2:
            return None
        d = "M" + " L".join(f"{x} {y}" for x, y in pts) + (" Z" if tag == "polygon" else "")
        return parse_path(d)
    if tag == "line":
        a = complex(_num(el, "x1"), _num(el, "y1"))
        b = complex(_num(el, "x2"), _num(el, "y2"))
        return Path(Line(a, b))
    return None


def load_shapes(svg_file):
    """Return a list of shapes {subpaths, fill, stroke} with all transforms
    applied. fill/stroke are (r,g,b) or None."""
    root = ET.parse(svg_file).getroot()
    shapes = []

    def walk(el, matrix, fill, stroke):
        tag = el.tag.split("}")[-1]
        if tag in ("defs", "clipPath", "mask", "symbol", "style", "title", "desc", "metadata"):
            return
        if el.get("transform"):
            matrix = matrix @ parse_transform(el.get("transform"))
        fill = _prop(el, "fill", fill)
        stroke = _prop(el, "stroke", stroke)
        path = element_to_path(el, tag)
        if path is not None and len(path) > 0:
            if not np.allclose(matrix, np.eye(3)):
                path = transform_path(path, matrix)
            subs = [s for s in path.continuous_subpaths() if len(s) > 0]
            fc, sc = parse_color(fill), parse_color(stroke)
            if subs and (fc or sc):
                shapes.append({"subpaths": subs, "fill": fc, "stroke": sc})
        for child in el:
            walk(child, matrix, fill, stroke)

    walk(root, np.eye(3), "black", "none")  # SVG default: black fill, no stroke
    return shapes


# --------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------
def sample_subpath(subpath, step):
    """Polyline (N,2) approximating one continuous subpath, ~`step` units apart."""
    pts = []
    for seg in subpath:
        n = max(2, int(math.ceil(seg.length(error=1e-3) / step)) + 1)
        for t in np.linspace(0, 1, n, endpoint=False):
            p = seg.point(t)
            pts.append((p.real, p.imag))
    end = subpath[-1].end
    pts.append((end.real, end.imag))
    return np.array(pts)


def resample(poly, spacing):
    """Re-space a polyline so points are `spacing` apart along its length."""
    d = np.hypot(*np.diff(poly, axis=0).T)
    cum = np.concatenate([[0], np.cumsum(d)])
    total = cum[-1]
    if total == 0:
        return poly[:1]
    n = max(2, int(math.ceil(total / spacing)) + 1)
    s = np.linspace(0, total, n)
    return np.column_stack([np.interp(s, cum, poly[:, 0]), np.interp(s, cum, poly[:, 1])])


def poly_area(p):
    x, y = p[:, 0], p[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _inside_evenodd(polys, pts):
    """Even-odd point-in-polygon: True for each point inside the closed polylines."""
    inside = np.zeros(len(pts), bool)
    px, py = pts[:, 0][:, None], pts[:, 1][:, None]
    for p in polys:
        x0, y0, x1, y1 = p[:-1, 0], p[:-1, 1], p[1:, 0], p[1:, 1]
        cond = ((y0 <= py) & (y1 > py)) | ((y1 <= py) & (y0 > py))
        with np.errstate(divide="ignore", invalid="ignore"):
            xi = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
        inside ^= ((cond & (px < xi)).sum(axis=1) % 2) == 1
    return inside


def scanline_rows(polys, spacing):
    """Even-odd scanline fill. Returns list of (y, x0, x1) row segments."""
    edges = []
    for p in polys:
        q = np.vstack([p, p[:1]]) if not np.allclose(p[0], p[-1]) else p
        edges.append(np.column_stack([q[:-1], q[1:]]))  # x0 y0 x1 y1
    e = np.vstack(edges)
    lo = np.minimum(e[:, 1], e[:, 3])
    hi = np.maximum(e[:, 1], e[:, 3])
    rows = []
    for y in np.arange(lo.min() + spacing / 2, hi.max(), spacing):
        hit = e[(lo <= y) & (y < hi)]
        if len(hit) < 2:
            continue
        t = (y - hit[:, 1]) / (hit[:, 3] - hit[:, 1])
        xs = np.sort(hit[:, 0] + t * (hit[:, 2] - hit[:, 0]))
        for a, b in zip(xs[0::2], xs[1::2]):
            if b - a > 1e-6:
                rows.append((y, a, b))
    return rows


def chain_rows(rows):
    """Group scanline segments into vertical chains: a segment joins the chain of
    the row above when their x-ranges overlap. Each chain is stitched in
    serpentine order with no jumps inside it."""
    by_row = {}
    for r in rows:
        by_row.setdefault(round(r[0], 6), []).append(r)
    ys = sorted(by_row)
    used = set()
    chains = []
    for i, y in enumerate(ys):
        for seg in by_row[y]:
            if id(seg) in used:
                continue
            chain = [seg]
            used.add(id(seg))
            j = i + 1
            while j < len(ys):
                _, a, b = chain[-1]
                best, best_ov = None, 0.0
                for cand in by_row[ys[j]]:
                    if id(cand) in used:
                        continue
                    ov = min(b, cand[2]) - max(a, cand[1])
                    if ov > best_ov:
                        best, best_ov = cand, ov
                if best is None:
                    break
                chain.append(best)
                used.add(id(best))
                j += 1
            chains.append(chain)
    return chains


# --------------------------------------------------------------------------
# Colour reduction (weighted k-means) -> a small set of thread colours
# --------------------------------------------------------------------------
def quantize(colors, weights, k, iters=25):
    X = np.array(colors, float)
    w = np.maximum(np.array(weights, float), 1e-9)
    centers = [X[np.argmax(w)]]
    while len(centers) < k:
        d = np.min([((X - c) ** 2).sum(1) for c in centers], axis=0) * np.sqrt(w)
        centers.append(X[np.argmax(d)])
    centers = np.array(centers)
    for _ in range(iters):
        assign = np.argmin(((X[:, None, :] - centers[None]) ** 2).sum(2), axis=1)
        for c in range(k):
            m = assign == c
            if m.any():
                centers[c] = (X[m] * w[m, None]).sum(0) / w[m].sum()
    assign = np.argmin(((X[:, None, :] - centers[None]) ** 2).sum(2), axis=1)
    return assign, np.rint(centers).astype(int)


def luminance(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


# --------------------------------------------------------------------------
# Pattern building
# --------------------------------------------------------------------------
def prepare_items(shapes, o):
    """Everything before stitching: drop background/specks/white, scale to mm,
    reduce colours. Returns (items, palette, thread_order, notes, scale)."""
    # Scale/centre from the analytic bounding boxes of the kept shapes.
    def shape_bbox(s):
        b = [sp.bbox() for sp in s["subpaths"]]  # (xmin, xmax, ymin, ymax)
        return (min(v[0] for v in b), max(v[1] for v in b),
                min(v[2] for v in b), max(v[3] for v in b))

    boxes = [shape_bbox(s) for s in shapes]
    gx0, gx1 = min(b[0] for b in boxes), max(b[1] for b in boxes)
    gy0, gy1 = min(b[2] for b in boxes), max(b[3] for b in boxes)

    notes = []
    if not o.keep_background and len(shapes) > 1:
        b = boxes[0]
        if (b[1] - b[0]) >= 0.95 * (gx1 - gx0) and (b[3] - b[2]) >= 0.95 * (gy1 - gy0):
            shapes, boxes = shapes[1:], boxes[1:]
            notes.append("dropped full-page background shape (use --keep-background to keep it)")
            gx0, gx1 = min(b[0] for b in boxes), max(b[1] for b in boxes)
            gy0, gy1 = min(b[2] for b in boxes), max(b[3] for b in boxes)
    if not shapes:
        raise InputError("Nothing left to stitch after removing the background.")
    if gx1 - gx0 <= 0:
        raise InputError("Artwork has zero width.")

    scale = (o.width_mm * UNITS_PER_MM) / (gx1 - gx0)  # SVG units -> 0.1 mm
    centre = np.array([(gx0 + gx1) / 2, (gy0 + gy1) / 2])
    step = 0.3 * UNITS_PER_MM / scale  # ~0.3 mm sampling for smooth curves

    # Sample every shape into mm-scaled polylines (centred on the origin).
    recs = []
    for s in shapes:
        polys = [(sample_subpath(sp, step) - centre) * scale for sp in s["subpaths"]]
        area_mm2 = sum(poly_area(p) for p in polys) / (UNITS_PER_MM ** 2)
        color = s["fill"] or s["stroke"]
        recs.append({"polys": polys, "area": area_mm2, "color": color,
                     "filled": bool(s["fill"]) and o.fill,
                     "white": bool(o.drop_white and luminance(color) >= 225)})

    # Traced art stacks shapes: a near-white shape sitting on a coloured one is really a
    # hole in it. Before discarding white shapes, cut them out of the shape beneath.
    holes = 0
    if o.drop_white:
        for j, rj in enumerate(recs):
            if not rj["white"] or (o.fill and rj["area"] < o.min_area_mm2):
                continue
            pts = np.vstack(rj["polys"])
            pts = pts[:: max(1, len(pts) // 12)]
            lo, hi = pts.min(axis=0), pts.max(axis=0)
            for i in range(j - 1, -1, -1):
                ri = recs[i]
                if ri["white"] or not ri["filled"]:
                    continue
                allp = np.vstack(ri["polys"])
                if (allp.min(axis=0) > lo).any() or (allp.max(axis=0) < hi).any():
                    continue
                if _inside_evenodd(ri["polys"], pts).all():
                    ri["polys"] = ri["polys"] + rj["polys"]
                    ri["area"] -= rj["area"]
                    holes += 1
                    break

    items = []
    dropped = white = 0
    for r in recs:
        if r["white"]:
            white += 1
            continue
        if r["filled"] and r["area"] < o.min_area_mm2:
            dropped += 1
            continue
        items.append({"polys": r["polys"], "area": max(r["area"], 1e-6),
                      "color": r["color"], "filled": r["filled"]})
    if holes:
        notes.append(f"cut {holes} hole(s) where near-white shapes sat on top of coloured shapes")
    if dropped:
        notes.append(f"dropped {dropped} speck(s) smaller than {o.min_area_mm2} mm² (--min-area-mm2)")
    if white:
        notes.append(f"dropped {white} near-white shape(s) (--drop-white): leave that area as bare fabric")
    if not items:
        raise InputError("Nothing left to stitch (all shapes too small or white).")

    # Reduce colours to a handful of threads; light threads first, dark last.
    uniq = sorted({it["color"] for it in items})
    if o.colors and len(uniq) > o.colors:
        idx = {c: i for i, c in enumerate(uniq)}
        wts = np.zeros(len(uniq))
        for it in items:
            wts[idx[it["color"]]] += it["area"]
        assign, centers = quantize(uniq, wts, o.colors)
        for it in items:
            it["thread"] = int(assign[idx[it["color"]]])
        palette = [tuple(int(v) for v in c) for c in centers]
        notes.append(f"reduced {len(uniq)} colours to {o.colors} thread colours (--colors)")
    else:
        for it in items:
            it["thread"] = uniq.index(it["color"])
        palette = list(uniq)
    order = sorted(set(it["thread"] for it in items), key=lambda t: -luminance(palette[t]))
    if len(order) > 10:
        notes.append(f"WARNING: {len(order)} thread colours - the XL-6000 needs a manual "
                     "colour change for each; lower --colors")
    return items, palette, order, notes, scale


def build_pattern(shapes, o):
    items, palette, order, notes, _ = prepare_items(shapes, o)

    pattern = pyembroidery.EmbPattern()
    cur = None
    trimmed = True  # nothing to trim before the first stitch

    def goto(pt):
        """Jump (never a real stitch) to pt, then take the first needle drop."""
        nonlocal cur, trimmed
        x, y = float(pt[0]), float(pt[1])
        pattern.add_stitch_absolute(pyembroidery.JUMP, x, y)
        pattern.add_stitch_absolute(pyembroidery.STITCH, x, y)
        cur = (x, y)
        trimmed = False

    def stitch_to(pt):
        nonlocal cur, trimmed
        x, y = float(pt[0]), float(pt[1])
        pattern.add_stitch_absolute(pyembroidery.STITCH, x, y)
        cur = (x, y)
        trimmed = False

    def trim_between():
        nonlocal trimmed
        if not trimmed:
            pattern.add_stitch_relative(pyembroidery.TRIM, 0, 0)
            trimmed = True

    def run(poly, spacing_mm):
        pts = resample(poly, spacing_mm * UNITS_PER_MM)
        trim_between()
        goto(pts[0])
        for p in pts[1:]:
            stitch_to(p)

    threads = []
    for n, t in enumerate(order):
        c = palette[t]
        th = pyembroidery.EmbThread()
        th.set_color(*[int(v) for v in c])
        pattern.add_thread(th)
        threads.append(c)
        if n:
            pattern.color_change()
            trimmed = True
        for it in (i for i in items if i["thread"] == t):
            if it["filled"]:
                for chain in chain_rows(scanline_rows(it["polys"], o.row_mm * UNITS_PER_MM)):
                    for k, (y, a, b) in enumerate(chain):
                        seg = np.array([[a, y], [b, y]] if k % 2 == 0 else [[b, y], [a, y]])
                        pts = resample(seg, o.fill_stitch_mm * UNITS_PER_MM)
                        if k == 0:
                            if cur is not None and not trimmed and math.hypot(
                                    pts[0][0] - cur[0], pts[0][1] - cur[1]) <= 3 * UNITS_PER_MM:
                                stitch_to(pts[0])  # short hop: travel stitch, no trim
                            else:
                                trim_between()
                                goto(pts[0])
                        else:
                            stitch_to(pts[0])
                        for p in pts[1:]:
                            stitch_to(p)
                trim_between()
            if not it["filled"] or not o.no_outline:
                for pl in it["polys"]:
                    run(pl, o.stitch_mm)
            trim_between()

    pattern.add_stitch_relative(pyembroidery.END, 0, 0)
    return pattern, threads, notes


# --------------------------------------------------------------------------
# Preview + stats (reads back the file that was actually written)
# --------------------------------------------------------------------------
def preview_and_stats(stitch_file, png_file, threads):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pat = pyembroidery.read(stitch_file)
    fig, ax = plt.subplots(figsize=(8, 8), dpi=130)
    ax.set_facecolor("#c9c9c9")  # neutral "fabric" so white and black threads both show
    n_stitch = n_jump = n_trim = 0
    longest = 0.0
    prev = None
    ti = 0
    per_thread = [0] * max(1, len(threads))
    for x, y, cmd in pat.stitches:
        c = cmd & 0xFF
        col = tuple(v / 255 for v in threads[min(ti, len(threads) - 1)]) if threads else "#1f4e9c"
        if c == pyembroidery.STITCH:
            n_stitch += 1
            per_thread[min(ti, len(per_thread) - 1)] += 1
            if prev is not None:
                ax.plot([prev[0] / 10, x / 10], [prev[1] / 10, y / 10],
                        color=col, lw=0.6, solid_capstyle="round")
                longest = max(longest, math.hypot(x - prev[0], y - prev[1]) / 10)
        elif c == pyembroidery.JUMP:
            n_jump += 1
        elif c == pyembroidery.TRIM:
            n_trim += 1
        elif c == pyembroidery.COLOR_CHANGE:
            ti += 1
        prev = (x, y)
    b = pat.bounds()
    ax.set_aspect("equal")
    ax.invert_yaxis()
    ax.set_xlabel("mm")
    ax.set_ylabel("mm")
    ax.set_title(f"{os.path.basename(stitch_file)}  ·  {n_stitch} stitches, "
                 f"{len(threads)} colour(s)", fontsize=10)
    fig.tight_layout()
    fig.savefig(png_file)
    plt.close(fig)
    return {
        "stitches": n_stitch, "jumps": n_jump, "trims": n_trim,
        "width_mm": (b[2] - b[0]) / 10, "height_mm": (b[3] - b[1]) / 10,
        "longest_stitch_mm": longest, "per_thread": per_thread,
    }


# --------------------------------------------------------------------------
def make_parser():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", help="path to the input .svg")
    ap.add_argument("--format", default="dst", metavar="FMT[,FMT...]",
                    help="output format(s), comma-separated to write several at once: "
                         + ", ".join(FORMATS) + " (default dst; Singer XL-6000 reads dst/xxx). "
                         "The preview is drawn from the first one listed.")
    ap.add_argument("--width-mm", type=float, default=80.0,
                    help="stitched design width in mm (default 80; check your hoop size)")
    ap.add_argument("--stitch-mm", type=float, default=2.0,
                    help="outline stitch length in mm (default 2.0)")
    ap.add_argument("--fill", action="store_true",
                    help="also fill the shapes with rows of stitches")
    ap.add_argument("--no-outline", action="store_true",
                    help="with --fill, skip the outline stitching around filled shapes")
    ap.add_argument("--row-mm", type=float, default=0.4,
                    help="fill row spacing in mm (default 0.4)")
    ap.add_argument("--fill-stitch-mm", type=float, default=3.0,
                    help="max stitch length inside fill rows (default 3.0)")
    ap.add_argument("--colors", type=int, default=5,
                    help="max thread colours; more are merged (default 5, 0 = keep all)")
    ap.add_argument("--min-area-mm2", type=float, default=1.0,
                    help="with --fill, drop shapes smaller than this (default 1.0)")
    ap.add_argument("--drop-white", action="store_true",
                    help="skip near-white shapes (stitch on white fabric instead)")
    ap.add_argument("--keep-background", action="store_true",
                    help="keep a full-page background rectangle (dropped by default)")
    ap.add_argument("--out-dir", default="output")
    ap.add_argument("--max-kb", type=float, default=MAX_KB_DEFAULT,
                    help=f"max SVG size in KB (default {MAX_KB_DEFAULT})")
    return ap


def main(argv=None):
    a = make_parser().parse_args(argv)

    try:
        validate_input(a.image, a.max_kb)
        shapes = load_shapes(a.image)
        if not shapes:
            raise InputError("No usable paths/shapes found in the SVG.")
        pattern, threads, notes = build_pattern(shapes, a)
    except InputError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    os.makedirs(a.out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(a.image))[0]
    formats = [f.strip().lower().lstrip(".") for f in a.format.split(",") if f.strip()]
    bad = [f for f in formats if f not in FORMATS]
    if bad or not formats:
        print(f"Error: unknown format {', '.join(bad) or '(none)'}. "
              f"Choose from: {', '.join(FORMATS)}", file=sys.stderr)
        return 1
    png_file = os.path.join(a.out_dir, f"{base}_preview.png")

    out_files = []
    for f in formats:
        out_file = os.path.join(a.out_dir, f"{base}.{f}")
        pyembroidery.write(pattern, out_file)
        out_files.append(out_file)
    stats = preview_and_stats(out_files[0], png_file, threads)
    out_file = ", ".join(out_files)

    for n in notes:
        print(f"Note        : {n}")
    print(f"Stitch file : {out_file}")
    print(f"Preview     : {png_file}")
    print(f"Size        : {stats['width_mm']:.1f} x {stats['height_mm']:.1f} mm")
    print(f"Stitches    : {stats['stitches']}  jumps: {stats['jumps']}  "
          f"trims: {stats['trims']}  longest stitch: {stats['longest_stitch_mm']:.1f} mm")
    print("Thread order (light to dark; change thread at each step):")
    for i, c in enumerate(threads):
        n = stats["per_thread"][i] if i < len(stats["per_thread"]) else 0
        print(f"  {i + 1}. #{c[0]:02X}{c[1]:02X}{c[2]:02X}  {n} stitches")
    return 0


if __name__ == "__main__":
    sys.exit(main())

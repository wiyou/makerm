#!/usr/bin/env python3
"""stitch_gui.py - one window for svg_check.py + svg2stitch.py.

Step 1  Drop one .svg on the drop zone (or click it to browse).
        The file is analysed with svg_check and a before/after picture is shown.
Step 2  The form is pre-filled with svg_check's recommended settings. Change anything you
        like; the equivalent command line is shown live. "Render Stitch" runs svg2stitch and
        pops up the stitch preview. Editing the form afterwards clears the preview.

Drag and drop needs the optional `tkinterdnd2` package. Without it the drop zone still works
as a click-to-browse button.

Run it from this folder:   .venv/bin/python stitch_gui.py
"""
import contextlib
import io
import os
import queue
import shlex
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, ttk

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)  # svg2stitch writes ./output relative to the working directory

import svg2stitch as s2s  # noqa: E402
import svg_check  # noqa: E402

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    HAVE_DND = True
except ImportError:  # pragma: no cover - depends on the install
    HAVE_DND = False

try:
    from PIL import Image, ImageTk
except ImportError:  # pragma: no cover
    Image = ImageTk = None

FORMAT_CHOICES = list(s2s.FORMATS)  # dst, xxx, pes, pec, exp, jef, vp3, u01, tbf
DEFAULT_FILL_STITCH_MM = 3.0
DEFAULT_OUTLINE_MM = 2.0  # lowest allowed: --stitch-mm
DEFAULT_ROW_MM = 0.4  # lowest allowed: --row-mm
DEFAULT_MIN_AREA = 1.0
DEFAULT_MAX_KB = int(s2s.MAX_KB_DEFAULT)
MAX_COLORS_CHOICES = [str(i) for i in range(0, 15)]
PYTHON_CMD = r".venv\Scripts\python" if sys.platform == "win32" else ".venv/bin/python"


# ---------------------------------------------------------------------------
# Pure logic (no Tk): recommendations -> form values -> argument list.
# ---------------------------------------------------------------------------
def recommend(path):
    """Run svg_check on `path`. Returns (form_defaults, report, shapes)."""
    ns = s2s.make_parser().parse_args([path])  # borrow the converter's argparse defaults
    ns.hoop = None
    ns.width_mm = None
    ns.colors = None
    ns.min_area_mm2 = None
    ns.drop_white = None
    ns.fill = None
    ns.keep_background = False
    ns.max_kb = s2s.MAX_KB_DEFAULT
    s2s.validate_input(path, max_kb=float("inf"))
    r, shapes = svg_check.analyze(path, ns)
    o = r["opts"]
    form = {
        "format": "dst",
        "fill_stitch": DEFAULT_FILL_STITCH_MM,
        "fill": bool(o.fill),
        "width": float(o.width_mm),
        "no_outline": False,
        "outline": DEFAULT_OUTLINE_MM,
        "row": DEFAULT_ROW_MM,
        "colors": max(0, min(14, int(o.colors))),
        "drop_white": bool(o.drop_white),
        "min_area": float(o.min_area_mm2) if o.fill else DEFAULT_MIN_AREA,
        "keep_bg": bool(o.keep_background),
        "max_kb": max(1, min(999, int(round(o.max_kb)))),
    }
    return form, r, shapes


def _num(text, label, minimum=None, maximum=None, integer=False):
    """Parse a text box. Returns (value, error)."""
    t = str(text).strip()
    if not t or t == ".":
        return None, f"{label}: enter a number"
    try:
        v = int(t) if integer else float(t)
    except ValueError:
        return None, f"{label}: must be numeric"
    if minimum is not None and v < minimum:
        return None, f"{label}: must be at least {minimum:g}"
    if maximum is not None and v > maximum:
        return None, f"{label}: must be at most {maximum:g}"
    return v, None


def build_args(path, f):
    """Form dict of raw values -> (svg2stitch argument list, [errors])."""
    errs = []

    def get(key, label, **kw):
        v, e = _num(f[key], label, **kw)
        if e:
            errs.append(e)
        return v

    width = get("width", "Width(mm)", minimum=1)
    fill_stitch = get("fill_stitch", "Stitch Width", minimum=0.1)
    outline = get("outline", "Stitch Length of outlines(mm)", minimum=DEFAULT_OUTLINE_MM)
    row = get("row", "Fill row space(mm)", minimum=DEFAULT_ROW_MM)
    min_area = get("min_area", "Minimum Area(mm2)", minimum=0)
    max_kb = get("max_kb", "Max SVG Size", minimum=1, maximum=999, integer=True)
    colors = int(f["colors"])
    if errs:
        return None, errs

    args = [path, "--format", f["format"], "--width-mm", f"{width:g}", "--colors", str(colors)]
    if f["fill"]:
        args.append("--fill")
        if f["no_outline"]:
            args.append("--no-outline")
    if fill_stitch != DEFAULT_FILL_STITCH_MM:
        args += ["--fill-stitch-mm", f"{fill_stitch:g}"]
    if outline != DEFAULT_OUTLINE_MM:
        args += ["--stitch-mm", f"{outline:g}"]
    if row != DEFAULT_ROW_MM:
        args += ["--row-mm", f"{row:g}"]
    if min_area != DEFAULT_MIN_AREA:
        args += ["--min-area-mm2", f"{min_area:g}"]
    if f["drop_white"]:
        args.append("--drop-white")
    if f["keep_bg"]:
        args.append("--keep-background")
    if max_kb != DEFAULT_MAX_KB:
        args += ["--max-kb", str(max_kb)]
    return args, []


def command_text(args):
    return " ".join([PYTHON_CMD, "svg2stitch.py"] + [shlex.quote(a) for a in args])


# ---------------------------------------------------------------------------
class App:
    def __init__(self, root):
        self.root = root
        root.title("SVG to Stitch")
        root.minsize(420, 260)
        root.geometry("840x760")
        self.path = None
        self.q = queue.Queue()
        self.busy = False
        self.popup = None
        self.rendered = False
        self.photos = {}
        self.tmpdir = tempfile.mkdtemp(prefix="stitchgui_")
        self._loading = False

        self.v = {
            "format": tk.StringVar(value="dst"),
            "fill_stitch": tk.StringVar(value=str(DEFAULT_FILL_STITCH_MM)),
            "fill": tk.BooleanVar(value=False),
            "width": tk.StringVar(value="80"),
            "no_outline": tk.BooleanVar(value=False),
            "outline": tk.StringVar(value=str(DEFAULT_OUTLINE_MM)),
            "row": tk.StringVar(value=str(DEFAULT_ROW_MM)),
            "colors": tk.StringVar(value="5"),
            "drop_white": tk.BooleanVar(value=False),
            "min_area": tk.StringVar(value=str(DEFAULT_MIN_AREA)),
            "keep_bg": tk.BooleanVar(value=False),
            "max_kb": tk.StringVar(value=str(DEFAULT_MAX_KB)),
        }
        self._build_ui()
        for var in self.v.values():
            var.trace_add("write", self._on_change)
        self._set_form_enabled(False)
        self._refresh_command()
        root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ---- layout ------------------------------------------------------------
    def _build_ui(self):
        root = self.root
        # Everything lives in a scrollable frame so small or resized windows can still
        # reach the Render Stitch button.
        bg = ttk.Style().lookup("TFrame", "background") or root.cget("bg")
        canvas = tk.Canvas(root, highlightthickness=0, bg=bg)
        vsb = ttk.Scrollbar(root, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        r = ttk.Frame(canvas)
        win = canvas.create_window((0, 0), window=r, anchor="nw")
        r.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        self.canvas = canvas

        def wheel(e):
            if e.widget.winfo_toplevel() is not root:
                return
            if r.winfo_reqheight() <= canvas.winfo_height():
                return
            if e.num == 4:
                step = -2
            elif e.num == 5:
                step = 2
            elif sys.platform == "darwin":
                step = -e.delta
            else:
                step = -int(e.delta / 120) * 2
            canvas.yview_scroll(step, "units")

        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind_all(ev, wheel)
        pad = {"padx": 10, "pady": 4}
        top = ttk.Frame(r)
        top.pack(fill="x", **pad)

        hint = "Drop an .svg file here" if HAVE_DND else "Click to choose an .svg file"
        if HAVE_DND:
            hint += "\n(or click to browse)"
        # ttk label so the colours follow the light/dark theme
        self.drop = ttk.Label(top, text=hint, relief="groove", borderwidth=3, cursor="hand2",
                              anchor="center", justify="center", padding=22, font=("Helvetica", 14))
        self.drop.pack(fill="x")
        self.drop.bind("<Button-1>", lambda e: self._browse())
        if HAVE_DND:
            self.drop.drop_target_register(DND_FILES)
            self.drop.dnd_bind("<<Drop>>", self._on_drop)

        row = ttk.Frame(r)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="Filename:", font=("Helvetica", 11, "bold")).pack(side="left")
        self.file_lbl = ttk.Label(row, text="(none)", wraplength=700)
        self.file_lbl.pack(side="left", padx=6)

        self.prev_lbl = ttk.Label(r, text="Preview appears here after you add a file", anchor="center",
                                  relief="sunken")
        self.prev_lbl.pack(fill="both", expand=True, **pad)

        self.rec_lbl = ttk.Label(r, text="", wraplength=780, justify="left")
        self.rec_lbl.pack(fill="x", **pad)

        form = ttk.LabelFrame(r, text="Settings (pre-filled from the recommendation)")
        form.pack(fill="x", **pad)
        self.form = form
        self.widgets = {}

        num = (r.register(lambda s: s == "" or _is_partial_float(s)), "%P")
        int3 = (r.register(lambda s: s == "" or (s.isdigit() and len(s) <= 3)), "%P")

        def entry(key, valid):
            e = ttk.Entry(form, textvariable=self.v[key], width=10, validate="key", validatecommand=valid)
            self.widgets[key] = e
            return e

        def check(key):
            c = ttk.Checkbutton(form, variable=self.v[key])
            self.widgets[key] = c
            return c

        fmt = ttk.Combobox(form, textvariable=self.v["format"], values=FORMAT_CHOICES, width=8,
                           state="readonly")
        self.widgets["format"] = fmt
        colors = ttk.Combobox(form, textvariable=self.v["colors"], values=MAX_COLORS_CHOICES, width=8,
                              state="readonly")
        self.widgets["colors"] = colors

        # two columns of (label, field) pairs
        left = [
            ("Format:", fmt),
            ("Stitch Width (mm):", entry("fill_stitch", num)),
            ("Fill:", check("fill")),
            ("Width(mm):", entry("width", num)),
            ("No Outline:", check("no_outline")),
            ("Stitch Length of outlines(mm):", entry("outline", num)),
            ("Fill row space(mm):", entry("row", num)),
        ]
        right = [
            ("Maximum Colors (0 = all):", colors),
            ("Drop White:", check("drop_white")),
            ("Minimum Area(mm2):", entry("min_area", num)),
            ("Keep Background:", check("keep_bg")),
            ("Max SVG Size (KB):", entry("max_kb", int3)),
        ]
        for i, (t, w) in enumerate(left):
            ttk.Label(form, text=t).grid(row=i, column=0, sticky="e", padx=(8, 4), pady=2)
            w.grid(row=i, column=1, sticky="w", pady=2)
        for i, (t, w) in enumerate(right):
            ttk.Label(form, text=t).grid(row=i, column=2, sticky="e", padx=(24, 4), pady=2)
            w.grid(row=i, column=3, sticky="w", pady=2)

        cmdf = ttk.LabelFrame(r, text="Command")
        cmdf.pack(fill="x", **pad)
        # read-only but selectable Text; default colours follow the system theme
        self.cmd_lbl = tk.Text(cmdf, height=4, wrap="word", font=("Menlo", 11), relief="flat",
                               borderwidth=0, highlightthickness=0)
        self.cmd_lbl.pack(fill="x", padx=6, pady=4)
        self.cmd_lbl.bind("<Key>", self._cmd_key)

        bar = ttk.Frame(r)
        bar.pack(fill="x", **pad)
        self.render_btn = ttk.Button(bar, text="Render Stitch", command=self._render)
        self.render_btn.pack(side="left")
        ttk.Button(bar, text="Copy command", command=self._copy).pack(side="left", padx=8)
        self.status = ttk.Label(bar, text="", wraplength=560)
        self.status.pack(side="left", padx=8)

    # ---- file intake -------------------------------------------------------
    def _browse(self):
        if self.busy:
            return
        p = filedialog.askopenfilename(title="Choose an SVG", filetypes=[("SVG", "*.svg"), ("All", "*.*")])
        if p:
            self._load(p)

    def _on_drop(self, event):
        files = self.root.tk.splitlist(event.data)
        if len(files) != 1:
            self._say("Please drop exactly one file.")
            return
        self._load(files[0])

    def _load(self, path):
        if self.busy:
            return
        path = os.path.abspath(path)
        if not path.lower().endswith(".svg"):
            self._say("Only .svg files are accepted (not bitmaps or other formats).")
            return
        self.busy = True
        self._close_popup()
        self.path = path
        self.file_lbl.config(text=path)
        self.prev_lbl.config(text="Analysing...", image="")
        self.rec_lbl.config(text="")
        self._set_form_enabled(False)
        self._say("Analysing the SVG...")
        threading.Thread(target=self._analyse_worker, args=(path,), daemon=True).start()

    def _analyse_worker(self, path):
        try:
            form, r, shapes = recommend(path)
            png = os.path.join(self.tmpdir, "check.png")
            svg_check.write_preview(r, shapes, r["opts"], png)
            self.q.put(("analysed", path, form, r, png))
        except s2s.InputError as e:
            self.q.put(("error", f"Error: {e}"))
        except Exception as e:  # keep the GUI alive on any analysis failure
            self.q.put(("error", f"Could not analyse the file: {e}"))

    # ---- render ------------------------------------------------------------
    def _render(self):
        if self.busy or not self.path:
            return
        args, errs = build_args(self.path, self._raw())
        if errs:
            self._say("; ".join(errs))
            return
        self.busy = True
        self._close_popup()
        self.render_btn.state(["disabled"])
        self._say("Rendering...")
        threading.Thread(target=self._render_worker, args=(args,), daemon=True).start()

    def _render_worker(self, args):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                code = s2s.main(args)
        except Exception as e:
            buf.write(f"\nError: {e}")
            code = 1
        self.q.put(("rendered", code, buf.getvalue(), args))

    # ---- queue from workers --------------------------------------------------
    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                getattr(self, "_h_" + msg[0])(*msg[1:])
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _h_error(self, text):
        self.busy = False
        self.path = None
        self.file_lbl.config(text="(none)")
        self.prev_lbl.config(text="No preview", image="")
        self._say(text)

    def _h_analysed(self, path, form, r, png):
        self.busy = False
        self._loading = True
        try:
            for k, val in form.items():
                var = self.v[k]
                var.set(val if isinstance(var, tk.BooleanVar) else str(val))
        finally:
            self._loading = False
        self._set_form_enabled(True)
        self._show_image(self.prev_lbl, png, 780, 250, "pre")
        notes = [f"! {w}" for w in r["warnings"]] + [f"- {i}" for i in r["info"]]
        self.rec_lbl.config(text="\n".join(notes[:6]))
        self._refresh_command()
        self._say("Review the settings, then press Render Stitch.")

    def _h_rendered(self, code, out, args):
        self.busy = False
        self.render_btn.state(["!disabled"])
        if code != 0:
            self._say(out.strip().splitlines()[-1] if out.strip() else "Render failed.")
            return
        self.rendered = True
        base = os.path.splitext(os.path.basename(self.path))[0]
        png = os.path.join(s2s_out_dir(args), f"{base}_preview.png")
        summary = [ln for ln in out.splitlines() if ln.startswith(("Stitch file", "Size", "Stitches"))]
        self._say("Done.  " + "   ".join(s.strip() for s in summary))
        self._open_popup(png, out)

    # ---- popup preview ---------------------------------------------------------
    def _open_popup(self, png, out):
        self._close_popup()
        top = tk.Toplevel(self.root)
        top.title("Stitch preview")
        self.popup = top
        lbl = ttk.Label(top)
        lbl.pack(padx=8, pady=8)
        self._show_image(lbl, png, 700, 700, "popup")
        ttk.Label(top, text="\n".join(out.strip().splitlines()[:12]), justify="left",
                  font=("Menlo", 9)).pack(anchor="w", padx=10, pady=(0, 8))
        top.protocol("WM_DELETE_WINDOW", self._close_popup)

    def _close_popup(self):
        if self.popup is not None:
            try:
                self.popup.destroy()
            except tk.TclError:
                pass
            self.popup = None

    # ---- form plumbing -----------------------------------------------------------
    def _raw(self):
        return {k: v.get() for k, v in self.v.items()}

    def _on_change(self, *_):
        if self._loading:
            return
        self._update_outline_state()
        if self.rendered or self.popup is not None:
            self.rendered = False
            self._close_popup()
            if not self.busy:
                self._say("Settings changed - press Render Stitch to regenerate the files and preview.")
        self._refresh_command()

    def _update_outline_state(self):
        w = self.widgets["no_outline"]
        if self.v["fill"].get() and self.path:
            w.state(["!disabled"])
        else:
            w.state(["disabled"])
            if self.v["no_outline"].get():
                self.v["no_outline"].set(False)

    def _set_form_enabled(self, on):
        for k, w in self.widgets.items():
            if isinstance(w, ttk.Combobox):
                w.config(state="readonly" if on else "disabled")
            else:
                w.state(["!disabled"] if on else ["disabled"])
        self.render_btn.state(["!disabled"] if on else ["disabled"])
        self._update_outline_state()

    def _cmd_key(self, e):
        # allow copy / select-all (Cmd or Ctrl), arrows and navigation; block typing
        if e.state & 0x4 or e.state & 0x8 or e.state & 0x10 or e.keysym in (
                "Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
            return None
        return "break"

    def _set_cmd(self, text, error=False):
        self.cmd_lbl.tag_configure("err", foreground="#e5534b")
        self.cmd_lbl.delete("1.0", "end")
        self.cmd_lbl.insert("1.0", text, "err" if error else "")

    def _refresh_command(self):
        if not self.path:
            self._set_cmd("(drop a file to see the command)")
            return
        args, errs = build_args(self.path, self._raw())
        if errs:
            self._set_cmd("Fix: " + "; ".join(errs), error=True)
            self.render_btn.state(["disabled"])
        else:
            self._set_cmd(command_text(args))
            if not self.busy:
                self.render_btn.state(["!disabled"])

    def _copy(self):
        t = self.cmd_lbl.get("1.0", "end").strip()
        self.root.clipboard_clear()
        self.root.clipboard_append(t)
        self._say("Command copied.")

    def _say(self, text):
        self.status.config(text=text)

    def _show_image(self, label, png, maxw, maxh, key):
        if Image is None:
            label.config(text=f"(install Pillow to show images) {png}")
            return
        im = Image.open(png)
        im.thumbnail((maxw, maxh))
        ph = ImageTk.PhotoImage(im)
        self.photos[key] = ph  # keep a reference or Tk drops it
        label.config(image=ph, text="")

    def _close(self):
        self._close_popup()
        self.root.destroy()


def s2s_out_dir(args):
    if "--out-dir" in args:
        return args[args.index("--out-dir") + 1]
    return "output"


def _is_partial_float(s):
    if s.count(".") > 1:
        return False
    return s.replace(".", "", 1).isdigit() or s == "."


def main():
    root = TkinterDnD.Tk() if HAVE_DND else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

# svg2stitch

Command-line tool that converts an SVG into an embroidery stitch file
(`.dst`, `.xxx` and several other formats) and a PNG preview. It is a script version of
[Embroidery-Digitizer](https://github.com/sanjithudupa/Embroidery-Digitizer)
(backend only), aimed at the Singer Quantum XL-6000.

## Setup

Needs Python 3.8+ and four packages (`pyembroidery`, `svgpathtools`, `numpy`,
`matplotlib`). A virtual environment with them is already in `.venv/`.

To set up somewhere else:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

On Windows use `.venv\Scripts\pip` and `.venv\Scripts\python`.

## Windows 11 quick install

No programming knowledge needed. You need about 5 minutes and an internet connection.

1. **Install Python.** Download the Windows installer from
   <https://www.python.org/downloads/> (Python 3.10 or newer). In the installer, **tick
   "Add python.exe to PATH"**, then choose *Install Now*. The default install includes Tk,
   which the app window needs.
2. **Get the project folder** (clone it, or download the ZIP from GitHub and unzip it).
3. **Double-click `setup_windows.bat`.** It creates a `.venv` folder and installs everything
   in `requirements.txt` (including drag and drop support). Wait for "Setup complete".
4. **Double-click `run_gui.bat`** to open the app. Drag an `.svg` onto the drop zone.

If Windows SmartScreen warns about the `.bat` files, choose *More info* > *Run anyway*
(they only create the virtual environment and start the app; open them in Notepad to check).

The same steps by hand, in PowerShell from the project folder:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python stitch_gui.py
```

The command-line tools work the same way on Windows, with `.venv\Scripts\python` in place of
`.venv/bin/python`:

```powershell
.venv\Scripts\python svg_check.py samples\test.svg
.venv\Scripts\python svg2stitch.py samples\test.svg --fill
```

Troubleshooting:

- *"Python was not found"*: reinstall Python and tick **Add python.exe to PATH**, or use `py -3`.
- *"No module named tkinter"*: re-run the Python installer, choose *Modify*, and tick
  *tcl/tk and IDLE*.
- *Drop zone says "Click to choose"*: `tkinterdnd2` is missing; re-run `setup_windows.bat`.
  Clicking the zone to browse still works.
- Stitch files and previews are written to the `output` folder next to the app.
- To copy a stitch file to the machine, see "Using the result" below.

## Desktop app: `stitch_gui.py`

A single window that runs both scripts for you.

1. **Drop one `.svg`** on the drop zone (or click it to browse). The file name is shown, the
   file is checked with `svg_check`, and a before/after picture appears below it. (Tk cannot
   draw SVG itself, so the picture is a PNG rendered by the checker.)
2. **Review the form.** It is pre-filled with the recommended settings. The full command line
   for your choices is shown live under the form. **Render Stitch** writes the stitch file and
   preview into `output/` and pops up the stitch preview. Change any field afterwards and the
   preview is cleared until you render again.

Form fields map to options like so: Format `--format`, Stitch Width `--fill-stitch-mm`,
Fill `--fill`, Width `--width-mm`, No Outline `--no-outline` (only enabled with Fill),
Stitch Length of outlines `--stitch-mm` (min 2.0), Fill row space `--row-mm` (min 0.4),
Maximum Colors `--colors` (0 keeps every colour), Drop White `--drop-white`,
Minimum Area `--min-area-mm2`, Keep Background `--keep-background`, Max SVG Size `--max-kb`.
Options left at their defaults are left out of the command.

```bash
.venv/bin/pip install -r requirements.txt   # adds tkinterdnd2 for drag and drop
.venv/bin/python stitch_gui.py
```

![The Stitch app window](document/PreviewScreen.png)

Tk must be available in your Python. On Homebrew Python: `brew install python-tk@3.14`
(match your Python version). Without `tkinterdnd2` the drop zone becomes click-to-browse.

## Pre-flight check: `svg_check.py`

### Why it exists

Whether an SVG stitches well depends on more than the SVG looking good on screen.
Auto-traced images can contain over a thousand tiny shapes and hundreds of
slightly different colors. A white background rectangle gets stitched as a box.
Fine lines turn to mush at stitching size, and the design may not fit your hoop.
Running `svg2stitch.py` blind on such a file gives you a pile of stitches and
trial and error.

`svg_check.py` is a dry run. It looks at the SVG, tells you what
`svg2stitch.py` will do with it, warns about problems, and suggests settings
(including a command you can copy). It never writes a stitch file unless you ask
it to with `--run`.

### What it does

1. **Reads the SVG** the same way `svg2stitch.py` does: same shape support,
   transforms and colors.
2. **Decides what to do** with the background, near-white shapes, specks, colors
   and fill, using simple rules (listed under Options). Anything you pass on the
   command line replaces the rule's choice.
3. **Dry-runs the real stitch builder** with those settings, so the stitch, jump,
   trim and color-change counts are what a real run will produce.
4. **Reports** what will happen, warnings, suggested fixes, and a recommended command.
5. **Optionally** writes a cleaned SVG, a before/after picture, or runs the stitching.

### Quick example

```bash
.venv/bin/python svg_check.py samples/auspice_nice.svg --hoop-mm 100x100 \
    --write-clean clean.svg --preview check.png
```

Shortened output:

```
File       : samples/auspice_nice.svg
Size       : 412 KB   Shapes: 1206
Design     : 71 x 95 mm at --width-mm 71.1
WHAT svg2stitch WILL DO WITH THIS FILE
  - Drop full-page background : yes
  - Drop near-white shapes    : yes  (327 found)
  - Drop specks < 2 mm²       : kept 107 shapes
  - Thread colours            : 1  (suggested 1; 3 distinct colour groups)
  - Fill shapes               : yes
  => about 8,347 stitches, 355 jumps, 355 trims, 0 colour change(s), 71 x 95 mm
THINGS TO LOOK AT
  ! 99 of 107 filled shapes (25% of the stitched area) are thinner than 0.8 mm ...
  ! File is 412 KB; svg2stitch's default limit is 256 KB.
RECOMMENDED COMMAND
  .venv/bin/python svg2stitch.py samples/auspice_nice.svg --fill --width-mm 71.1 --colors 1 --min-area-mm2 2 --drop-white --max-kb 450
```

### Reading the report

| Term | Meaning |
|---|---|
| **Stitch** | One needle penetration. More stitches means a longer sew time and a stiffer result. |
| **Jump** | The needle moves to a new spot without stitching, dragging the thread. Each jump may leave a thread to snip. |
| **Trim** | A command to cut the thread, written before a jump. The machine's support for trims varies, so check yours. |
| **Colour change** | A stop where you swap the thread by hand. The XL-6000 has one needle. |
| **Speck** | A filled shape smaller than `--min-area-mm2`. Too small to stitch cleanly. |
| **Background** | The first shape in the file, if it covers about the whole artwork (at least 95% of its width and height). |
| **Near-white** | A shape whose color is very light (brightness 225 or more out of 255). Treated as fabric, not thread. |
| **Thin detail** | A filled shape narrower than about 0.8 mm at stitching size, estimated as 2 x area / perimeter. |

### Options

```
svg_check.py IMAGE [options]
```

**Input and size**

| Option | Default | What it does |
|---|---|---|
| `IMAGE` | (required) | The `.svg` to check. Bitmaps (PNG/JPG) are rejected, as in `svg2stitch.py`. There is no size limit here: a big file is reported with a warning instead of an error. |
| `--hoop-mm WxH` | none | Your embroidery area in mm, for example `100x100`. The auto width is then chosen to fit inside with a 5% margin. If you give an explicit `--width-mm` that doesn't fit, it warns and suggests a width that does. Without a hoop, the auto width is 80 mm and nothing is checked against a hoop. Look up your machine's real embroidery area before relying on this. |
| `--width-mm N` | auto | Stitched width in mm. Height follows the artwork's proportions. |
| `--max-kb N` | `256` | The size limit `svg2stitch.py` will use. If the file is larger, the checker doesn't fail. It warns and recommends a bigger `--max-kb`, rounded up to the next 50 KB. |

**Settings you can override.** Each of these is chosen automatically unless you
pass it. The report is recomputed with your value, so you can try "what if"
settings before stitching.

| Option | Auto rule | What it does |
|---|---|---|
| `--fill` / `--no-fill` | Fill if any remaining shape has a fill color. | Fill shapes with rows of stitches, or outlines only. |
| `--colors N` | Merges colors closer than a set distance, counts the groups covering at least 3% of the stitched area, and caps it at 6 (minimum 1). | Maximum number of thread colors. Smaller shades merge into the nearest main color. `0` keeps every color and warns above 8. |
| `--min-area-mm2 N` | The smallest of 1, 2, 3, 5, 8 or 12 that leaves 150 shapes or fewer. If none does, 5. With no fill, 0. | Drops filled shapes smaller than N mm². Fewer shapes means fewer trims and a cleaner result. The report's threshold table shows how many shapes each value keeps. |
| `--drop-white` / `--no-drop-white` | On if near-white shapes make up at least 2% of the filled area. | Leave near-white shapes out so the fabric shows through. Use white fabric, or pass `--no-drop-white` to stitch them. |
| `--keep-background` | off | Keep a page-sized background shape instead of dropping it. Use it if that shape is part of the design, for example a colored patch. |

In the threshold table, "area of dropped shapes" can look large for traced art.
Small shapes there usually sit on top of bigger ones, so that area is mostly
still covered when the big shape is stitched.

**Outputs and actions**

| Option | What it does |
|---|---|
| `--write-clean OUT.svg` | Writes a simplified SVG with the background, specks, near-white shapes and extra colors already applied, in stitching order (light to dark). Open it in Inkscape to adjust by hand. It is stored as straight line segments in 0.1 mm units, and holes are kept. The checker also prints a second command for stitching from it, which turns the filters off since they were already applied. |
| `--preview OUT.png` | Writes a side-by-side picture. Left: the original, all shapes. Right: what will be stitched after the filters, in thread colors. Use it to see what got dropped. |
| `--run` | After the report, runs `svg2stitch.py` with the recommended settings and writes the stitch files and preview as usual. |
| `--no-dry-run` | Skips the stitch-count estimate. Faster on very large files, but the report then has no stitch, jump or trim counts. |

### Warnings you may see

| Warning | What to do |
|---|---|
| File is N KB; default limit is 256 KB | Pass the suggested `--max-kb` to `svg2stitch.py`, or simplify the SVG. |
| First shape covers the whole artwork and isn't near-white | It is treated as a background and dropped. If it is part of your design, add `--keep-background`. |
| Near-white shapes will be stitched in white thread | You passed `--no-drop-white`. Remove it if you meant them to be bare fabric. |
| N thread colors means N-1 manual changes | Lower `--colors`. |
| Filled shapes thinner than 0.8 mm | Make the design larger with `--width-mm`, or remove the fine detail. Appears when thin shapes are more than 15% of the stitched area. |
| Design is bigger than the hoop | Use the suggested `--width-mm`. |
| Over 20,000 stitches, or over 6 thread colors | Consider a smaller `--width-mm`, fewer `--colors`, or a higher `--min-area-mm2`. |
| `<gradient>`, `<clipPath>`, `<mask>`, `<text>`, `<image>`, `<filter>`, `<use>`, `<pattern>` found | Not supported. Gradients become flat colors, clips, masks and filters are ignored, and text, images and `<use>` clones are skipped. Convert text to paths, ungroup clones, and flatten the effects in your editor. |

### Notes

- The recommendations are rules of thumb, not guarantees. Always look at the
  preview. I have not tested any stitch output on a real machine.
- **Traced images:** shapes are often stacked, with near-white shapes on top of
  colored ones acting as holes. When `--drop-white` is on, `svg2stitch.py` cuts
  those shapes out of the colored shape beneath so the holes stay open. This only
  works when the white shape sits fully inside one colored shape. A white shape
  that overlaps an edge is just dropped.
- For the cleanest results, re-trace the image with fewer colors (3 to 4), a higher
  speckle filter, and cutout mode if your tracer has it.

## Quick start

```bash
.venv/bin/python svg2stitch.py samples/test.svg --fill --width-mm 60
```

Outputs go to `./output/` by default:

| File | What it is |
|---|---|
| `<name>.<format>` | Stitch file to copy to the machine, one per `--format` |
| `<name>_preview.png` | Render drawn from the file that was written, so it shows what the machine will get |

The tool also prints the design size, stitch/jump/trim counts, the longest
stitch, and the thread order.

## Input rules

- **SVG only.** PNG/JPG and other bitmaps are rejected. Trace them to SVG first
  (Inkscape: Path > Trace Bitmap, or VTracer).
- **Size limit:** 256 KB by default (the original app's limit). Raise it with `--max-kb`.
- Supported shapes: `path`, `rect`, `circle`, `ellipse`, `line`, `polyline`,
  `polygon`, with element and group `transform`s applied.
- Fill and stroke colors are read from the `fill`/`stroke` attributes or `style`.

## Parameters

```
svg2stitch.py IMAGE [options]
```

| Option | Default | What it does |
|---|---|---|
| `IMAGE` | (required) | Path to the input `.svg`. |
| `--format FMT[,FMT...]` | `dst` | Output format. Give several, comma-separated, to write them all in one run (see [Output formats](#output-formats)). |
| `--width-mm N` | `80` | Stitched width in mm. Height follows the aspect ratio. Check this against your hoop. |
| `--fill` | off | Fill shapes with rows of stitches. Without it you get outlines only. |
| `--no-outline` | off | With `--fill`, skip the outline stitching around filled shapes. |
| `--stitch-mm N` | `2.0` | Stitch length for outlines, in mm. |
| `--row-mm N` | `0.4` | Spacing between fill rows, in mm. Smaller is denser. |
| `--fill-stitch-mm N` | `3.0` | Maximum stitch length inside fill rows, in mm. |
| `--colors N` | `5` | Maximum thread colors. Extra colors are merged to the nearest. `0` keeps every color. |
| `--min-area-mm2 N` | `1.0` | With `--fill`, drop shapes smaller than this many mm². Removes specks from traced images. |
| `--drop-white` | off | Skip near-white shapes so that area stays bare fabric (use white fabric). |
| `--keep-background` | off | Keep a full-page background rectangle. It is dropped by default. |
| `--out-dir DIR` | `output` | Where to write the stitch file and preview. |
| `--max-kb N` | `256` | Maximum SVG size in KB. |

## Output formats

`--format` takes one format or a comma-separated list. Each one is written
next to the others, named `<name>.<ext>`:

```bash
.venv/bin/python svg2stitch.py logo.svg --fill --format dst,xxx,pes
```

| Format | Used by | Stores thread colors? |
|---|---|---|
| `dst` (default) | Tajima; the most widely accepted format | No |
| `xxx` | Singer / Compucon | Yes |
| `pes` | Brother / Babylock / Deco | Yes |
| `pec` | Brother (older machines) | Yes |
| `exp` | Melco / Bernina | No |
| `jef` | Janome / Elna | Yes |
| `vp3` | Pfaff / Husqvarna Viking | Yes |
| `u01` | Barudan | See below |
| `tbf` | Tajima Barudan | See below |

Notes:

- **Singer XL-6000:** its documentation lists `dst` and `xxx`. Use one of those.
  The other formats are for other brands' machines.
- **Verified:** I wrote every format above from the same design and read each
  file back. All had identical stitch counts and size. For `dst`, `xxx`, `pes`,
  `pec`, `exp`, `jef` and `vp3` the color-change stops also read back. I have not
  tested any of these files on a real machine.
- **`u01` and `tbf`:** my read-back showed no color-change stops, so don't rely on
  them for multi-color designs. Use them for single-color work only.
- **Colors:** formats marked "No" carry only the stop positions, not the thread
  colors. The tool prints the thread order so you know which color goes at each stop.
- **Preview:** it is drawn from the first format you list. When you write several,
  all of them come from the same stitch data.
- Any other name gives an error that lists the valid choices.

## Recipes

**Simple line art or a single-color logo**

```bash
.venv/bin/python svg2stitch.py logo.svg --fill --width-mm 70
```

**Outline only (no fill), Singer .XXX format**

```bash
.venv/bin/python svg2stitch.py logo.svg --format xxx --width-mm 70
```

**Color trace from VTracer (many shapes and colors)**

```bash
.venv/bin/python svg2stitch.py traced.svg --fill --colors 3 --drop-white --min-area-mm2 3 --width-mm 80 --max-kb 500
```

## Using the result

1. Open `<name>_preview.png` and check the shape, size, and thread order. Blue
   lines are stitches. The preview colors come from the thread list, and the
   machine doesn't read colors from the file.
2. Copy the `.dst` or `.xxx` to the machine by the method that works for you
   (Singer card or serial transfer). I haven't tested these files on the
   XL-6000, so do a small test stitch-out on scrap fabric first.
3. The machine has one needle, so change the thread by hand at each color
   change. The tool prints the order, light to dark.

## Tips

- **Too many stitches or jumps?** Raise `--min-area-mm2`, lower `--colors`, or
  re-trace the image with fewer colors.
- **Fabric puckers?** Increase `--row-mm` (for example `0.5`) for a lighter fill.
- **Design too big for the hoop?** Lower `--width-mm`.
- **Shapes look wrong or off to one side?** The SVG may use features not
  supported here (clip paths, masks, gradients, text). Convert text to paths and
  flatten the SVG in Inkscape.
- **Thin details look rough** (for example crown points in the sample): stitch the
  design larger, or remove those details before tracing.

## Limitations

- One thread color per shape. No gradients, underlay, pull compensation, or
  stitch-angle control.
- Fill is straight horizontal rows. Satin stitching is not supported.
- Shapes are stitched grouped by color, light to dark, so a dark shape lands on
  top of a light one even if the SVG layered them the other way.
- The preview draws each stitch as a hairline, so fills look streakier than real
  thread.

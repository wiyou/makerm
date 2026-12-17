# svg2stitch

Command-line tool that converts an SVG into an embroidery stitch file
(`.dst` or `.xxx`) and a PNG preview. It is a script version of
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

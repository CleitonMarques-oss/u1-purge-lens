# U1 Purge Lens

Audit multi-tool G-code for toolchange purge waste — before you print.
Built for Snapmaker U1 multi-toolhead workflows; works on any
OrcaSlicer/PrusaSlicer-style G-code with `T<n>` tool changes.

Multi-material prints quietly burn filament and time on every tool
change. Slicers show one total; they don't tell you *which* color pair
(A→B) is eating your spool. Purge Lens parses the exact G-code the
printer will execute and reports:

- tool changes, total vs. purge extrusion (mm, grams, % of total)
- average purge per change and estimated purge time
- the most wasteful tool-change pairs, so flushing volumes can be
  lowered only where it is safe (e.g. light→dark needs less than
  dark→light)

## Usage

```bash
python3 purge_lens.py your_print.gcode
python3 purge_lens.py --json your_print.gcode
python3 purge_lens.py --density 1.27 your_print.gcode   # PETG
python3 tests/test_purge_lens.py                        # self-test
```

No dependencies, Python 3.8+.

## How it works

Tracks per-tool extrusion (absolute `M82` and relative `M83`, `G92`
resets), detects purge blocks via slicer markers (`CP TOOLCHANGE`,
`;TYPE:Custom`, flush/wipe comments) plus post-change extrusion before
real printing moves, and aggregates purge by ordered tool pair.

## Honest limitations

- Developed with AI assistance and validated on synthetic +
  slicer-style sample G-code (`sample_multitool.gcode`, tests included).
- **Not yet validated on physical U1 hardware** — I don't own one yet.
  Numbers are estimates derived from the G-code itself. U1 owners:
  please run it on a real sliced file and tell me where it disagrees
  with your slicer totals; I'll fix it fast.
- Absolute-extrusion files without `G92` resets at tool changes can
  over-count the first purge of a tool.

## Roadmap

- Per-pair flushing-volume recommendations from measured purge
- HTML report with per-layer purge timeline
- OrcaSlicer post-processing script integration

# U1 Purge Lens

**Where did the filament actually go — purge, prime, skirt, support,
model, or retraction?** Free, zero-dependency Python audit of multi-tool
G-code, built for Snapmaker U1 workflows, usable on
OrcaSlicer/PrusaSlicer/Cura-style files with `T<n>` tool changes (and on
single-tool files with no `T` command at all). No printer, no install,
no account.

![Synthetic demo chart](demo_chart_synthetic.png)

*Chart above: the included synthetic demo file. Its per-pair prime
values are invented to exercise the attribution — not a real U1 print.*

## Validation status — read this first

| Claim | Status |
|---|---|
| Category math (purge/prime/skirt/support/model/other, retraction) | ✅ Verified on hand-computed fixtures: relative (M83) and absolute (M82+G92) versions of the same print agree exactly (`tests/fixtures/`, 46 tests) |
| Grams conversion | ✅ Formula-tested (1000 mm of 1.75 mm PLA = 2.9825 g) |
| Slicer-trailer cross-check | ⚠️ Implemented (Orca/Prusa `filament used [mm]/[g]`, Bambu header `total filament length/weight`, Cura, Simplify3D formats) and tested on synthetic trailer lines only |
| Real Snapmaker Orca U1 files | ❌ **Not yet validated** — no owner file tested |
| Physical U1 hardware | ❌ **Not validated** — author does not own a U1 |
| Built with AI assistance | ✅ Disclosed; code + tests public |

Numbers from the included demo are **synthetic** (generated file,
invented per-pair prime values). They show the report format, **not**
what a real U1 print costs. In particular: on the U1 each toolhead has
its own nozzle, the tower is a *prime* tower, and the default profile
does not extrude a colour-flush matrix — so do not expect black→white
"flush asymmetry" on a U1. This tool therefore classifies
`CP TOOLCHANGE` extrusion as **prime**, and only explicit
`FLUSH`/`PURGE` markers as **purge**.

## What it reports

- Net extrusion split into **purge / prime / skirt / support / model /
  other** (mm, % of total, grams), overall and per tool
- **Retraction** tracked separately: gross retract, gross unretract, net.
  Unretraction repays the same tool's retraction and is never counted as
  new filament in a category. Firmware retraction (G10/G11) is included
  when the file carries its M207/M208 lengths, and flagged when it does
  not
- Toolchange waste (purge+prime) **per ordered pair**: total, average
  per change, share of all waste — including pairs that primed **zero**,
  which are information, not absence. Tower upkeep not tied to a change
  is counted in prime but **not** attributed to a pair
- **Prime-tower upkeep**: purge+prime on layers after the first with
  *no* tool change (sparse-layer tower cost), from layer markers when
  present, else Z levels — plus waste and tool changes per layer in JSON
- **Slicer-trailer cross-check**: computed total vs the slicer's own
  `filament used` trailer, delta in mm and %, **and per tool** when the
  trailer lists per-tool values (catches a misattributed tool even when
  the grand total matches). A large delta flags a parser/mode problem
  instead of hiding it — this is the first thing to check on a real
  owner file. `--fail-if-trailer-delta-pct 1` exits 3 for CI use
- **Self-diagnosis warnings**: trailer mismatch (including a
  per-tool mismatch hiding behind a matching grand total), large `other`,
  unpaired retraction, unknown firmware-retract length, missing trailer
- **`--compare other.gcode`**: category/pair/upkeep deltas between two
  profiles of the same print — did that prime-volume change actually help?
- Estimated waste time from actual move distances; optional cost with
  `--price-per-kg` (your price, never invented)
- Human report, `--json`, and `--csv PATH` export for spreadsheets/CI

```
$ python3 purge_lens.py tests/fixtures/categories_relative.gcode
Tool changes:        1
Total extruded:      26.5 mm (net, ~0.079 g)
  purge            2.0 mm  (7.5472%, ~0.006 g)
  prime            5.5 mm  (20.7547%, ~0.0164 g)
  skirt            3.0 mm  (11.3208%, ~0.0089 g)
  support          0.0 mm  (0.0%, ~0.0 g)
  model           16.0 mm  (60.3774%, ~0.0477 g)
Retraction gross:    0.8 mm (unretract 0.8 mm, net 0.0 mm)
Toolchange waste:    7.5 mm purge+prime (28.3019% of total, ~0.0224 g)
Avg waste / change:  7.5 mm
Layers seen:         1 (from Z levels); tower upkeep 0 mm on 0 no-change layer(s)
Warning: no slicer trailer in file; computed total is not cross-checked
```

## How this differs — honestly

**vs. the slicer summary:** Orca/Snapmaker Orca reports total filament
and time. It does not split skirt vs. prime vs. support vs. model, does
not show retraction gross/net, and does not attribute waste to ordered
pairs. Purge Lens reads the same G-code the printer will execute and
splits it — then checks its own total against the slicer's trailer.

**vs. U1 Purge Ledger** (existing Innovation Fund project, same problem
area): the Ledger is currently **ahead on evidence** — it is validated
on real Snapmaker Orca files and has a browser version. Purge Lens now
also reports sparse-layer tower upkeep and a trailer cross-check, but
both are only synthetic-tested here; it is complementary, not a
replacement: it adds the full category split (skirt/support/model/
retraction included), per-tool trailer deltas, `--compare` between
profiles, CSV export, cross-slicer marker handling, and hand-computed
mathematical fixtures an evaluator can re-derive in minutes. If you own
a U1, run both on the same file — where they disagree, that
disagreement is the most valuable bug report either project can get.

## Classification rules (heuristic, disclosed)

Explicit `FLUSH`/`PURGE` → purge · `PRIME`/`WIPE_TOWER`/`WIPE_START`/
`EMPTY GRID`/`CP TOOLCHANGE` → prime · skirt/brim/ooze-shield sections
→ skirt · support/raft sections → support · other printing sections →
model · unmarked E-only extrusion right after a tool change → prime
(heuristic) · unmarked XY extrusion → model. Section labels are read
cross-slicer: Orca/Prusa/Cura `;TYPE:`, Bambu `; FEATURE:`,
Simplify3D `; feature …`, ideaMaker `;PRINTING:`; layer markers
include Bambu `; CHANGE_LAYER` alongside `;LAYER_CHANGE`/`;LAYER:n`. Section END markers
(`FLUSH END`, `WIPE_TOWER_END`, …) and real tool changes close a
section (the previous tool's section must not swallow the new tool's
prime), and slicer config-dump lines (`flush_volumes = …`) never
classify anything.

Handled: absolute (M82) and relative (M83) extrusion, `G91`-only
relative-E files (explicit M82/M83 always wins), `G92` resets,
G0/G00/G1/G01/G2/G3/G5 moves with true arc length, per-tool retraction
repayment, G10/G11 firmware retraction, `M221` flow, `M200` volumetric
extrusion, line-numbered/checksummed lines, UTF-8 BOM, gzip input, and
files with no `T` command (assumed T0). Binary `.bgcode` is rejected
with a clear message — export plain-text `.gcode`.

## Usage

```bash
python3 purge_lens.py your_print.gcode
python3 purge_lens.py --json your_print.gcode
python3 purge_lens.py --csv report.csv your_print.gcode
python3 purge_lens.py --density 1.27 --price-per-kg 20 your_print.gcode
python3 purge_lens.py profile_a.gcode --compare profile_b.gcode
python3 purge_lens.py --fail-if-trailer-delta-pct 1 your_print.gcode
python3 purge_lens.py demo_4tool_synthetic.gcode   # synthetic demo
python3 tests/test_purge_lens.py                   # 46 tests
```

## Limitations

- Marker-based: a slicer that emits different comments can misclassify;
  `other`, the category split and the trailer delta make that visible
  instead of silent.
- Absolute-extrusion files without `G92` at tool changes can over-count
  a tool's first extrusion.
- Tower upkeep layer attribution is a heuristic: a tool change at the
  very end of a layer with its prime on the next can shift upkeep by
  one layer. Without layer markers, layers come from Z levels and
  Z-hop can split a layer.
- Waste time is a feedrate/distance estimate (true arc length, but no
  acceleration model), not a motion-planner simulation.
- No real-file or hardware validation yet (see table above).

## Roadmap

1. Validation on real U1 owner files; fix markers where they disagree
2. OrcaSlicer post-processing integration (the `--fail-if-…` exit code
   is the first step)
3. Per-pair recommendations — only after real-file validation, never
   before (a wrong recommendation can cause colour bleed)

## License

MIT — see LICENSE.

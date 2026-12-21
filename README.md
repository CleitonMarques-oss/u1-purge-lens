# U1 Purge Lens

**Where did the filament actually go — purge, prime, skirt, model, or
retraction?** Free, zero-dependency Python audit of multi-tool G-code,
built for Snapmaker U1 workflows, usable on OrcaSlicer/PrusaSlicer-style
files with `T<n>` tool changes. No printer, no install, no account.

## Validation status — read this first

| Claim | Status |
|---|---|
| Category math (purge/prime/skirt/model/other, retraction) | ✅ Verified on hand-computed fixtures: relative (M83) and absolute (M82+G92) versions of the same print agree exactly (`tests/fixtures/`, 10 tests) |
| Grams conversion | ✅ Formula-tested (1000 mm of 1.75 mm PLA = 2.9825 g) |
| Real Snapmaker Orca U1 files | ❌ **Not yet validated** — no owner file tested |
| Physical U1 hardware | ❌ **Not validated** — author does not own a U1 |
| Built with AI assistance | ✅ Disclosed; code + tests public |

Numbers from the included demo are **synthetic** (generated file, invented
per-pair prime values). They show the report format, **not** what a real
U1 print costs. In particular: on the U1 each toolhead has its own
nozzle, the tower is a *prime* tower, and the default profile does not
extrude a colour-flush matrix — so do not expect black→white "flush
asymmetry" on a U1. This tool therefore classifies `CP TOOLCHANGE`
extrusion as **prime**, and only explicit `FLUSH`/`PURGE` markers as
**purge**.

## What it reports

- Net extrusion split into **purge / prime / skirt / model / other**
  (mm, % of total, grams), overall and per tool
- **Retraction** tracked separately: gross retract, gross unretract, net.
  Unretraction repays the same tool's retraction and is never counted as
  new filament in a category
- Toolchange waste (purge+prime) **per ordered pair**: total, average
  per change, share of all waste. Tower upkeep not tied to a change is
  counted in prime but **not** attributed to a pair
- Estimated waste time; optional cost with `--price-per-kg` (your price,
  never invented)
- Human report, `--json`, and `--csv PATH` export for spreadsheets/CI

```
$ python3 purge_lens.py tests/fixtures/categories_relative.gcode
Tool changes:        1
Total extruded:      26.5 mm (net)
  purge            2.0 mm  (7.5472%, ~0.006 g)
  prime            5.5 mm  (20.7547%, ~0.0164 g)
  skirt            3.0 mm  (11.3208%, ~0.0089 g)
  model           16.0 mm  (60.3774%, ~0.0477 g)
Retraction gross:    0.8 mm (unretract 0.8 mm, net 0.0 mm)
Toolchange waste:    7.5 mm purge+prime (28.3019% of total)
```

## How this differs — honestly

**vs. the slicer summary:** Orca/Snapmaker Orca reports total filament
and time. It does not split skirt vs. prime vs. model, does not show
retraction gross/net, and does not attribute waste to ordered pairs.
Purge Lens reads the same G-code the printer will execute and splits it.

**vs. U1 Purge Ledger** (existing Innovation Fund project, same problem
area): the Ledger is currently **ahead on evidence** — it is validated
on real Snapmaker Orca files, checks its total against the slicer's own
trailer, and answers a question this tool does not: what the prime
tower costs on layers with *no* tool change (sparse-layer upkeep), plus
a browser version. Purge Lens is complementary, not a replacement: it
adds the full category split (skirt/model/retraction included), CSV
export, cross-slicer marker handling, and hand-computed mathematical
fixtures an evaluator can re-derive in minutes. If you own a U1, run
both on the same file — where they disagree, that disagreement is the
most valuable bug report either project can get.

## Classification rules (heuristic, disclosed)

Explicit `FLUSH`/`PURGE` → purge · `PRIME`/`WIPE_TOWER`/`EMPTY GRID`/
`CP TOOLCHANGE` → prime · `;TYPE:Skirt/Brim` → skirt · other
`;TYPE:...` → model · unmarked E-only extrusion right after a tool
change → prime (heuristic) · unmarked XY extrusion → model.
Absolute (M82) and relative (M83) extrusion, `G92` resets, per-tool
retraction repayment, and G2/G3 arcs are handled.

## Usage

```bash
python3 purge_lens.py your_print.gcode
python3 purge_lens.py --json your_print.gcode
python3 purge_lens.py --csv report.csv your_print.gcode
python3 purge_lens.py --density 1.27 --price-per-kg 20 your_print.gcode
python3 tests/test_purge_lens.py   # 10 tests, hand-computed fixtures
```

## Limitations

- Marker-based: a slicer that emits different comments can misclassify;
  `other` and the category split make that visible instead of silent.
- Absolute-extrusion files without `G92` at tool changes can over-count
  a tool's first extrusion.
- Waste time is a feedrate estimate, not a motion-planner simulation.
- No real-file or hardware validation yet (see table above).

## Roadmap

1. Validation on real U1 owner files; fix markers where they disagree
2. Slicer-trailer cross-check (total vs. slicer's own grams)
3. Sparse-layer tower upkeep reporting
4. OrcaSlicer post-processing integration

## License

MIT — see LICENSE.

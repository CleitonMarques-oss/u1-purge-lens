#!/usr/bin/env python3
"""U1 Purge Lens — audit multi-tool G-code for toolchange purge waste.

Built for Snapmaker U1 (multi-toolhead) workflows, works on any
PrusaSlicer/OrcaSlicer/Bambu-style G-code that uses T<n> tool changes.

What it does (no printer required, pure G-code analysis):
  * counts tool changes and per-tool extrusion (mm of filament)
  * detects purge/wipe extrusions after each tool change (extrusion moves
    that happen before the next printing move at layer Z, or inside
    slicer-marked purge blocks: ;TYPE:Custom / ; CP TOOLCHANGE START ...)
  * estimates purge filament (mm, grams, % of total) and purge time
  * flags the most wasteful tool-change pairs (A->B) so the user can
    lower flushing volumes only where it is safe
  * emits a human report or JSON

Honesty note: developed and validated on synthetic + slicer-style sample
G-code. Not yet validated on physical U1 hardware; numbers are estimates
from the G-code itself, which is exactly what the printer will execute.
"""
import argparse
import json
import re
import sys
from collections import defaultdict

TOOL_RE = re.compile(r"^T(\d+)\b", re.I)
MOVE_RE = re.compile(r"^G[0-3]\b(.*)$", re.I)  # G2/G3 arcs extrude too
PARAM_RE = re.compile(r"([XYZEF])(-?\d*\.?\d+)", re.I)
PURGE_MARKERS = ("CP TOOLCHANGE", "TYPE:Custom", "FLUSH", "PURGE", "WIPE TOWER")


def parse(lines):
    tool = None
    abs_e = True
    e_pos = defaultdict(float)      # last absolute E per tool
    extruded = defaultdict(float)   # total filament per tool (mm)
    purge = defaultdict(float)      # purge filament per tool (mm)
    pair_purge = defaultdict(float) # (from_tool, to_tool) -> purge mm
    pair_count = defaultdict(int)
    changes = 0
    prev_tool = None
    in_purge_block = False
    pending_purge_tool = None       # tool whose post-change purge we track
    purge_time_s = 0.0
    feedrate = 1500.0               # mm/min default
    layer_changes = 0
    last_z = None

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        comment = ""
        if ";" in line:
            code, comment = line.split(";", 1)
            code, comment = code.strip(), comment.strip().upper()
        else:
            code = line
        if any(m in comment for m in PURGE_MARKERS):
            in_purge_block = True
        if "TOOLCHANGE END" in comment or comment.startswith("TYPE:") and "CUSTOM" not in comment:
            in_purge_block = False

        m = TOOL_RE.match(code)
        if m:
            new_tool = int(m.group(1))
            if tool is not None and new_tool != tool:
                changes += 1
                pair_count[(tool, new_tool)] += 1
                prev_tool = tool
                pending_purge_tool = new_tool
            tool = new_tool
            continue
        upper = code.upper()
        if upper.startswith("M82"):
            abs_e = True
            continue
        if upper.startswith("M83"):
            abs_e = False
            continue
        if upper.startswith("G92"):
            for axis, val in PARAM_RE.findall(code):
                if axis == "E" and tool is not None:
                    e_pos[tool] = float(val)
            continue
        m = MOVE_RE.match(code)
        if not m or tool is None:
            continue
        params = {a.upper(): v for a, v in PARAM_RE.findall(m.group(1))}
        if "F" in params:
            feedrate = float(params["F"])
        if "Z" in params:
            z = float(params["Z"])
            if last_z is not None and z > last_z + 0.01:
                layer_changes += 1
                pending_purge_tool = None  # new layer printing started
            last_z = z
        if "E" not in params:
            continue
        e_val = float(params["E"])
        delta = e_val - e_pos[tool] if abs_e else e_val
        if abs_e:
            e_pos[tool] = e_val
        # Net extrusion: retraction (delta<0) and the matching unretract
        # must cancel, not double-count as fresh filament.
        extruded[tool] += delta
        if delta <= 0:
            continue
        is_purge = in_purge_block or pending_purge_tool == tool
        # An XY move with extrusion is printing (wipe-tower XY purge is
        # inside a marked block), whatever its size. The old >2mm guard
        # counted every small post-change perimeter segment as purge and
        # never cleared pending, inflating purge for the whole layer.
        xy = ("X" in params or "Y" in params)
        if xy and not in_purge_block:
            is_purge = False
            pending_purge_tool = None
        if is_purge:
            purge[tool] += delta
            if prev_tool is not None:
                pair_purge[(prev_tool, tool)] += delta
            if feedrate > 0:
                purge_time_s += delta / feedrate * 60.0
    return {
        "tool_changes": changes,
        "layers_seen": layer_changes,
        "extruded_mm_by_tool": {str(k): round(v, 2) for k, v in sorted(extruded.items())},
        "purge_mm_by_tool": {str(k): round(v, 2) for k, v in sorted(purge.items())},
        "pair_purge_mm": {f"T{a}->T{b}": round(v, 2) for (a, b), v in
                          sorted(pair_purge.items(), key=lambda kv: -kv[1])},
        "pair_changes": {f"T{a}->T{b}": n for (a, b), n in sorted(pair_count.items())},
        "purge_time_s_est": round(purge_time_s, 1),
    }


def report(stats, diameter_mm=1.75, density_g_cm3=1.24):
    total = sum(stats["extruded_mm_by_tool"].values())
    purge_total = sum(stats["purge_mm_by_tool"].values())
    area = 3.14159265 * (diameter_mm / 2) ** 2          # mm^2
    grams = purge_total * area / 1000.0 * density_g_cm3  # mm^3 -> cm^3
    stats = dict(stats)
    stats["total_extruded_mm"] = round(total, 2)
    stats["total_purge_mm"] = round(purge_total, 2)
    stats["purge_pct_of_total"] = round(100 * purge_total / total, 2) if total else 0.0
    stats["purge_grams_est"] = round(grams, 2)
    stats["avg_purge_per_change_mm"] = (
        round(purge_total / stats["tool_changes"], 2) if stats["tool_changes"] else 0.0)
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit multi-tool G-code purge waste.")
    ap.add_argument("gcode", help="path to .gcode file (or - for stdin)")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--diameter", type=float, default=1.75)
    ap.add_argument("--density", type=float, default=1.24, help="g/cm3 (PLA=1.24)")
    args = ap.parse_args(argv)
    if args.diameter <= 0 or args.density <= 0:
        ap.error("--diameter and --density must be positive")
    lines = sys.stdin if args.gcode == "-" else open(args.gcode, encoding="utf-8", errors="ignore")
    stats = report(parse(lines), args.diameter, args.density)
    if args.json:
        print(json.dumps(stats, indent=2))
        return 0
    print(f"Tool changes:        {stats['tool_changes']}")
    print(f"Total extruded:      {stats['total_extruded_mm']} mm")
    print(f"Purge extruded:      {stats['total_purge_mm']} mm "
          f"({stats['purge_pct_of_total']}% of total, ~{stats['purge_grams_est']} g)")
    print(f"Avg purge / change:  {stats['avg_purge_per_change_mm']} mm")
    print(f"Purge time (est):    {stats['purge_time_s_est']} s")
    print("Most wasteful pairs (from->to: purge mm over N changes):")
    for pair, mm in list(stats["pair_purge_mm"].items())[:10]:
        print(f"  {pair}: {mm} mm over {stats['pair_changes'].get(pair, 0)} changes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

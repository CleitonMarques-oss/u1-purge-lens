#!/usr/bin/env python3
"""U1 Purge Lens — category audit of multi-tool G-code extrusion.

Separates net extrusion into purge / prime / skirt / model / other, tracks
retraction separately (gross retract + unretract, net zero when paired),
and attributes toolchange waste (purge+prime) to ordered tool pairs.

Classification is marker-based and heuristic:
  * explicit FLUSH/PURGE comments            -> purge
  * PRIME / WIPE_TOWER / EMPTY GRID comments -> prime
  * CP TOOLCHANGE blocks                     -> prime (on the U1 each head
    has its own nozzle; the toolchange extrusion is priming, and the
    default profile does not extrude a flush matrix in the tower)
  * ;TYPE:Skirt / Brim                       -> skirt
  * other ;TYPE:... printing sections        -> model
  * unmarked E-only extrusion right after a tool change -> prime
    (heuristic; disclosed in README)
  * unmarked XY extrusion                    -> model

Honesty note: validated on synthetic fixtures with hand-computed expected
values only. NOT validated on physical U1 hardware or real owner files.
"""
import argparse
import csv
import io
import json
import re
import sys
from collections import defaultdict

TOOL_RE = re.compile(r"^T(\d+)\b", re.I)
MOVE_RE = re.compile(r"^G[0-3]\b(.*)$", re.I)
PARAM_RE = re.compile(r"([XYZEF])(-?\d*\.?\d+)", re.I)
CATEGORIES = ("purge", "prime", "skirt", "model", "other")


def _category_from_comment(comment, current):
    c = comment.upper()
    if "TOOLCHANGE END" in c or "WIPE_TOWER_END" in c or "EMPTY GRID END" in c:
        return None
    if "FLUSH" in c or ("PURGE" in c and "PRIME" not in c):
        return "purge"
    if "PRIME" in c or "WIPE_TOWER" in c or "WIPE TOWER" in c or "EMPTY GRID" in c:
        return "prime"
    if "CP TOOLCHANGE" in c:
        return "prime"
    if c.startswith("TYPE:"):
        t = c[5:]
        if "SKIRT" in t or "BRIM" in t:
            return "skirt"
        if "PRIME" in t or "WIPE" in t:
            return "prime"
        if "CUSTOM" in t:
            return current
        return "model"
    return current


def parse(lines):
    tool = None
    abs_e = True
    e_pos = defaultdict(float)
    extruded = defaultdict(float)          # net mm per tool
    category = defaultdict(float)          # net mm per category
    category_by_tool = defaultdict(lambda: defaultdict(float))
    pair_waste = defaultdict(float)        # purge+prime per ordered pair
    pair_count = defaultdict(int)
    changes = 0
    prev_tool = None
    section = None                         # current marker category
    pending_tool = None                    # just-changed tool (heuristic)
    outstanding_retract = defaultdict(float)
    retract_gross = 0.0
    unretract_gross = 0.0
    waste_time_s = 0.0
    feedrate = 1500.0
    layer_changes = 0
    last_z = None

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        comment = ""
        if ";" in line:
            code, comment = line.split(";", 1)
            code, comment = code.strip(), comment.strip()
        else:
            code = line
        if comment:
            section = _category_from_comment(comment, section)
        m = TOOL_RE.match(code)
        if m:
            new_tool = int(m.group(1))
            if tool is not None and new_tool != tool:
                changes += 1
                pair_count[(tool, new_tool)] += 1
                prev_tool = tool
                pending_tool = new_tool
            tool = new_tool
            continue
        upper = code.upper()
        if upper.startswith("M82"):
            abs_e = True; continue
        if upper.startswith("M83"):
            abs_e = False; continue
        if upper.startswith("G92"):
            for axis, val in PARAM_RE.findall(code):
                if axis.upper() == "E" and tool is not None:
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
                pending_tool = None
            last_z = z
        if "E" not in params:
            continue
        e_val = float(params["E"])
        delta = e_val - e_pos[tool] if abs_e else e_val
        if abs_e:
            e_pos[tool] = e_val
        extruded[tool] += delta
        if delta < 0:
            retract_gross += -delta
            outstanding_retract[tool] += -delta
            continue
        if delta == 0:
            continue
        # Positive delta first repays outstanding retraction of same tool:
        # that part is unretraction, not new filament in any category.
        repay = min(delta, outstanding_retract[tool])
        if repay:
            unretract_gross += repay
            outstanding_retract[tool] -= repay
            delta -= repay
            if delta == 0:
                continue
        xy = ("X" in params or "Y" in params)
        if section in ("purge", "prime", "skirt"):
            cat = section
        elif section == "model":
            cat = "model"
        elif pending_tool == tool and not xy:
            cat = "prime"
        elif xy:
            cat = "model"
            pending_tool = None
        else:
            cat = "other"
        if xy and section not in ("purge", "prime", "skirt"):
            pending_tool = None
        category[cat] += delta
        category_by_tool[cat][tool] += delta
        if cat in ("purge", "prime"):
            if prev_tool is not None and pending_tool == tool:
                pair_waste[(prev_tool, tool)] += delta
            if feedrate > 0:
                waste_time_s += delta / feedrate * 60.0
    waste_by_tool = defaultdict(float)
    for cat in ("purge", "prime"):
        for t, v in category_by_tool[cat].items():
            waste_by_tool[t] += v
    return {
        "tool_changes": changes,
        "layers_seen": layer_changes,
        "extruded_mm_by_tool": {str(k): round(v, 4) for k, v in sorted(extruded.items())},
        "category_mm": {c: round(category.get(c, 0.0), 4) for c in CATEGORIES},
        "category_mm_by_tool": {c: {str(k): round(v, 4) for k, v in sorted(category_by_tool[c].items())}
                                for c in CATEGORIES if category_by_tool[c]},
        "retraction_mm_gross": round(retract_gross, 4),
        "unretraction_mm_gross": round(unretract_gross, 4),
        "retraction_net_mm": round(unretract_gross - retract_gross, 4),
        # Back-compat names: "purge" totals now mean toolchange waste
        # (purge+prime); the split is in category_mm.
        "purge_mm_by_tool": {str(k): round(v, 4) for k, v in sorted(waste_by_tool.items())},
        "pair_purge_mm": {f"T{a}->T{b}": round(v, 4) for (a, b), v in
                          sorted(pair_waste.items(), key=lambda kv: -kv[1])},
        "pair_changes": {f"T{a}->T{b}": n for (a, b), n in sorted(pair_count.items())},
        "purge_time_s_est": round(waste_time_s, 2),
    }


def grams_for_mm(mm, diameter_mm=1.75, density_g_cm3=1.24):
    area = 3.141592653589793 * (diameter_mm / 2) ** 2
    return mm * area / 1000.0 * density_g_cm3


def report(stats, diameter_mm=1.75, density_g_cm3=1.24, price_per_kg=None):
    total = sum(stats["extruded_mm_by_tool"].values())
    waste = stats["category_mm"]["purge"] + stats["category_mm"]["prime"]
    grams = grams_for_mm(waste, diameter_mm, density_g_cm3)
    stats = dict(stats)
    stats["total_extruded_mm"] = round(total, 4)
    stats["total_purge_mm"] = round(waste, 4)   # purge+prime waste
    stats["toolchange_waste_mm"] = round(waste, 4)
    stats["purge_pct_of_total"] = round(100 * waste / total, 4) if total else 0.0
    stats["category_pct_of_total"] = {
        c: (round(100 * v / total, 4) if total else 0.0)
        for c, v in stats["category_mm"].items()}
    stats["category_grams_est"] = {
        c: round(grams_for_mm(v, diameter_mm, density_g_cm3), 4)
        for c, v in stats["category_mm"].items()}
    stats["purge_grams_est"] = round(grams, 4)
    stats["avg_purge_per_change_mm"] = (
        round(waste / stats["tool_changes"], 4) if stats["tool_changes"] else 0.0)
    stats["pair_avg_purge_mm"] = {
        pair: round(mm / stats["pair_changes"][pair], 4)
        for pair, mm in stats["pair_purge_mm"].items()
        if stats["pair_changes"].get(pair)}
    if stats["pair_purge_mm"] and waste:
        top_pair, top_mm = next(iter(stats["pair_purge_mm"].items()))
        stats["top_pair"] = top_pair
        stats["top_pair_share_of_purge_pct"] = round(100 * top_mm / waste, 4)
    else:
        stats["top_pair"] = None
        stats["top_pair_share_of_purge_pct"] = 0.0
    if price_per_kg is not None:
        stats["purge_cost_est"] = round(grams / 1000.0 * price_per_kg, 4)
    return stats


def to_csv(stats):
    """Flat CSV: one row per category, then one row per ordered pair."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "key", "mm", "pct_of_total", "grams_est", "changes", "avg_mm_per_change"])
    for c in CATEGORIES:
        w.writerow(["category", c, stats["category_mm"][c],
                    stats.get("category_pct_of_total", {}).get(c, ""),
                    stats.get("category_grams_est", {}).get(c, ""), "", ""])
    w.writerow(["retraction", "gross_retract", stats["retraction_mm_gross"], "", "", "", ""])
    w.writerow(["retraction", "gross_unretract", stats["unretraction_mm_gross"], "", "", "", ""])
    for pair, mm in stats["pair_purge_mm"].items():
        w.writerow(["pair_waste_purge_plus_prime", pair, mm, "", "",
                    stats["pair_changes"].get(pair, ""),
                    stats.get("pair_avg_purge_mm", {}).get(pair, "")])
    return buf.getvalue()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit multi-tool G-code extrusion by category.")
    ap.add_argument("gcode", help="path to .gcode file (or - for stdin)")
    ap.add_argument("--json", action="store_true", help="emit JSON to stdout")
    ap.add_argument("--csv", metavar="PATH", help="also write CSV export to PATH (- for stdout)")
    ap.add_argument("--diameter", type=float, default=1.75)
    ap.add_argument("--density", type=float, default=1.24, help="g/cm3 (PLA=1.24)")
    ap.add_argument("--price-per-kg", type=float, default=None)
    args = ap.parse_args(argv)
    if args.diameter <= 0 or args.density <= 0:
        ap.error("--diameter and --density must be positive")
    if args.price_per_kg is not None and args.price_per_kg < 0:
        ap.error("--price-per-kg must not be negative")
    lines = sys.stdin if args.gcode == "-" else open(args.gcode, encoding="utf-8", errors="ignore")
    stats = report(parse(lines), args.diameter, args.density, args.price_per_kg)
    if args.csv:
        text = to_csv(stats)
        if args.csv == "-":
            print(text, end="")
        else:
            with open(args.csv, "w", encoding="utf-8", newline="") as f:
                f.write(text)
    if args.json:
        print(json.dumps(stats, indent=2))
        return 0
    if args.csv == "-":
        return 0
    print(f"Tool changes:        {stats['tool_changes']}")
    print(f"Total extruded:      {stats['total_extruded_mm']} mm (net)")
    for c in CATEGORIES:
        print(f"  {c:<7} {stats['category_mm'][c]:>10} mm  "
              f"({stats['category_pct_of_total'][c]}%, ~{stats['category_grams_est'][c]} g)")
    print(f"Retraction gross:    {stats['retraction_mm_gross']} mm "
          f"(unretract {stats['unretraction_mm_gross']} mm, net {stats['retraction_net_mm']} mm)")
    print(f"Toolchange waste:    {stats['toolchange_waste_mm']} mm purge+prime "
          f"({stats['purge_pct_of_total']}% of total, ~{stats['purge_grams_est']} g)")
    print(f"Avg waste / change:  {stats['avg_purge_per_change_mm']} mm")
    print(f"Waste time (est):    {stats['purge_time_s_est']} s")
    if "purge_cost_est" in stats:
        print(f"Waste cost (est):    {stats['purge_cost_est']} (at your --price-per-kg)")
    if stats["top_pair"]:
        print(f"Top pair:            {stats['top_pair']} = "
              f"{stats['top_pair_share_of_purge_pct']}% of toolchange waste")
    print("Pairs (from->to: purge+prime mm, avg mm/change, N changes):")
    for pair, mm in list(stats["pair_purge_mm"].items())[:10]:
        print(f"  {pair}: {mm} mm total, {stats['pair_avg_purge_mm'].get(pair, 0)} mm/change "
              f"over {stats['pair_changes'].get(pair, 0)} changes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

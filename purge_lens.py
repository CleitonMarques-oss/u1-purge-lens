#!/usr/bin/env python3
"""U1 Purge Lens — category audit of multi-tool G-code extrusion.

Separates net extrusion into purge / prime / skirt / support / model /
other, tracks retraction separately (gross retract + unretract, net zero
when paired), attributes toolchange waste (purge+prime) to ordered tool
pairs, and cross-checks the computed total against the slicer's own
trailer total when the file carries one.

Classification is marker-based and heuristic:
  * explicit FLUSH/PURGE comments            -> purge
  * PRIME / WIPE_TOWER / EMPTY GRID comments -> prime
  * CP TOOLCHANGE blocks                     -> prime (on the U1 each head
    has its own nozzle; the toolchange extrusion is priming, and the
    default profile does not extrude a flush matrix in the tower)
  * ;TYPE:Skirt / Brim                       -> skirt
  * ;TYPE:Support / Support interface / Raft -> support
  * other ;TYPE:... printing sections        -> model
  * unmarked E-only extrusion right after a tool change -> prime
    (heuristic; disclosed in README)
  * unmarked XY extrusion                    -> model
Section END markers (FLUSH END, PURGE END, PRIME END, WIPE_TOWER_END,
CP TOOLCHANGE END, ...) clear the section, a real tool change clears it
too (the previous tool's section must not swallow the new tool's prime),
and slicer config-dump lines ("key = value") never classify anything.
Cross-slicer section markers are recognised: Orca/Prusa/Cura ;TYPE:,
Bambu ; FEATURE:, Simplify3D "; feature ...", ideaMaker ;PRINTING:,
WIPE_START / FLUSH_START blocks, Bambu ; CHANGE_LAYER layer markers
and the Bambu header trailer (total filament length/weight).

Also reported: prime-tower upkeep (purge+prime on layers after the first
with no tool change, from layer markers when present, else Z levels),
per-tool slicer-trailer deltas when the trailer lists per-tool values,
self-diagnosis warnings (trailer mismatch, large "other", unpaired
retraction, unknown firmware-retract length), true arc length for the
waste-time estimate, a --compare mode for two profiles of the same
print, and --fail-if-trailer-delta-pct for CI/post-processing use.

Also handled: absolute (M82) / relative (M83) extrusion, G92 resets,
G0/G00/G1/G01/G2/G3/G5 moves, per-tool retraction repayment, firmware
retraction G10/G11 with M207/M208 lengths, flow multiplier M221,
volumetric extrusion M200, line-numbered/checksummed lines, UTF-8 BOM,
gzip-compressed input, and files with no explicit T command (assumed to
print on T0, as a printer powers on). Binary .bgcode is rejected with a
clear message instead of a silent zero report.

Honesty note: validated on synthetic fixtures with hand-computed expected
values only. NOT validated on physical U1 hardware or real owner files.
"""
import argparse
import csv
import gzip
import io
import json
import math
import re
import sys
from collections import defaultdict

TOOL_RE = re.compile(r"^T(\d+)\b", re.I)
MOVE_RE = re.compile(r"^G0*([0-35])\b(.*)$", re.I)
PARAM_RE = re.compile(r"([XYZEFIJR])(-?\d*\.?\d+)", re.I)
LAYER_MARKER_RE = re.compile(
    r"^(?:LAYER_CHANGE|CHANGE_LAYER|CHANGE_OF_LAYER|"
    r"LAYER:\s*(\d+)|LAYER\s+(\d+)\b)", re.I)
LINENO_RE = re.compile(r"^N\d+\s+", re.I)
CHECKSUM_RE = re.compile(r"\*\d+\s*$")
CONFIG_RE = re.compile(r"^[A-Za-z_][\w ]*(\[[^\]]*\])?\s*=")
CATEGORIES = ("purge", "prime", "skirt", "support", "model", "other")

TRAILER_MM_RE = re.compile(
    r"^(?:total )?filament used \[mm\]\s*=\s*([\d.,\s]+)$", re.I)
TRAILER_G_RE = re.compile(
    r"^(?:total )?filament used \[g\]\s*=\s*([\d.,\s]+)$", re.I)
CURA_TRAILER_RE = re.compile(
    r"^filament used:\s*([\d.,\s]+?)\s*(mm|m)$", re.I)
S3D_TRAILER_RE = re.compile(
    r"^filament length:\s*([\d.]+)\s*mm\b", re.I)
# Bambu Studio header: "; total filament length [mm] : 123.4, 56.7"
# and "; total filament weight [g] : ..." (colon, one value per filament).
BAMBU_TRAILER_MM_RE = re.compile(
    r"^total filament length \[mm\]\s*:\s*([\d.,\s]+)$", re.I)
BAMBU_TRAILER_G_RE = re.compile(
    r"^total filament weight \[g\]\s*:\s*([\d.,\s]+)$", re.I)


def _sum_number_list(text):
    total = 0.0
    seen = False
    for part in text.split(","):
        part = part.strip()
        if part:
            total += float(part)
            seen = True
    return total if seen else None


def _number_list(text):
    return [float(part) for part in text.split(",") if part.strip()]


def _trailer_from_comment(comment):
    """Return ('mm'|'grams', total, per_tool_list|None) for a trailer."""
    m = TRAILER_MM_RE.match(comment)
    if m:
        vals = _number_list(m.group(1))
        if vals:
            return ("mm", sum(vals), vals if len(vals) > 1 else None)
        return None
    m = TRAILER_G_RE.match(comment)
    if m:
        vals = _number_list(m.group(1))
        if vals:
            return ("grams", sum(vals), vals if len(vals) > 1 else None)
        return None
    m = CURA_TRAILER_RE.match(comment)
    if m:
        v = _sum_number_list(m.group(1))
        if v is None:
            return None
        return ("mm", v if m.group(2).lower() == "mm" else v * 1000.0, None)
    m = S3D_TRAILER_RE.match(comment)
    if m:
        return ("mm", float(m.group(1)), None)
    for regex, kind in ((BAMBU_TRAILER_MM_RE, "mm"),
                        (BAMBU_TRAILER_G_RE, "grams")):
        m = regex.match(comment)
        if m:
            vals = _number_list(m.group(1))
            if vals:
                return (kind, sum(vals), vals if len(vals) > 1 else None)
            return None
    return None


def _category_from_type_text(t, current):
    """Map a section-type label (TYPE:/FEATURE:/feature/PRINTING:) ."""
    if "SKIRT" in t or "BRIM" in t or "OOZE SHIELD" in t:
        return "skirt"
    if "SUPPORT" in t or "RAFT" in t:
        return "support"
    if "FLUSH" in t or "PURGE" in t:
        return "purge"
    if "PRIME" in t or "WIPE" in t:
        return "prime"
    if "CUSTOM" in t:
        return current
    return "model"


def _category_from_comment(comment, current):
    c = comment.upper()
    if CONFIG_RE.match(comment):
        return current  # config dump: "flush_volumes = ..." classifies nothing
    if "EXECUTABLE_BLOCK_END" in c:
        return None
    if "END" in c and any(k in c for k in
                           ("TOOLCHANGE", "WIPE", "EMPTY GRID", "FLUSH",
                            "PURGE", "PRIME")):
        return None
    # Cross-slicer section labels: Orca/Prusa/Cura ;TYPE:, Bambu
    # ; FEATURE:, Simplify3D "; feature ...", ideaMaker ;PRINTING:.
    # These must be checked before the generic keywords below, or e.g.
    # "; FEATURE: Outer wall" after a prime tower stays "prime".
    for prefix in ("TYPE:", "FEATURE:", "PRINTING:"):
        if c.startswith(prefix):
            return _category_from_type_text(c[len(prefix):], current)
    if c.startswith("FEATURE "):
        return _category_from_type_text(c[len("FEATURE "):], current)
    if "FLUSH" in c or ("PURGE" in c and "PRIME" not in c):
        return "purge"
    if ("PRIME" in c or "WIPE_TOWER" in c or "WIPE TOWER" in c
            or "WIPE_START" in c or "WIPE START" in c
            or "EMPTY GRID" in c):
        return "prime"
    if "CP TOOLCHANGE" in c:
        return "prime"
    return current


def parse(lines):
    tool = 0                      # printer powers on with T0 selected
    tool_explicit = False
    any_extrusion = False
    abs_e = True
    xyz_rel = False
    flow = 1.0                    # M221 multiplier
    volumetric_area = None        # M200: mm2, E values are mm3
    fw_retract_len = None         # M207 S<mm>
    fw_unretract_extra = 0.0      # M208 S<mm>
    fw_retract_events = 0
    e_pos = defaultdict(float)
    pos = {"X": None, "Y": None, "Z": None}
    extruded = defaultdict(float)
    category = defaultdict(float)
    category_by_tool = defaultdict(lambda: defaultdict(float))
    pair_waste = defaultdict(float)
    pair_count = defaultdict(int)
    changes = 0
    prev_tool = None
    section = None
    pending_tool = None
    outstanding_retract = defaultdict(float)
    retract_gross = 0.0
    unretract_gross = 0.0
    waste_time_s = 0.0
    feedrate = 1500.0
    layer_changes = 0
    print_z = None
    trailer = {"mm": None, "grams": None}
    trailer_by_tool = {"mm": None, "grams": None}
    e_mode_explicit = False       # M82/M83 seen; G90/G91 then leave E alone
    current_layer = 0
    layers_observed = {0}
    first_layer = 0
    seen_layer_marker = False
    layer_waste = defaultdict(float)    # purge+prime per layer
    layer_tool_changes = defaultdict(int)

    def add_positive(delta, xy, move_dist, feed):
        """Classify a positive delta; the part repaying this tool's
        outstanding retraction is unretraction, never a category."""
        nonlocal pending_tool, unretract_gross, waste_time_s
        repay = min(delta, outstanding_retract[tool])
        if repay:
            unretract_gross += repay
            outstanding_retract[tool] -= repay
            delta -= repay
            if delta == 0:
                return
        if section in ("purge", "prime", "skirt", "support"):
            cat = section
        elif section == "model":
            cat = "model"
        elif pending_tool == tool and not xy:
            cat = "prime"
        elif xy:
            cat = "model"
        else:
            cat = "other"
        if xy and cat in ("model", "skirt", "support"):
            pending_tool = None   # printing resumed; change window closed
        category[cat] += delta
        category_by_tool[cat][tool] += delta
        if cat in ("purge", "prime"):
            layer_waste[current_layer] += delta
            if prev_tool is not None and pending_tool == tool:
                pair_waste[(prev_tool, tool)] += delta
            if feed > 0:
                waste_time_s += move_dist / feed * 60.0

    for raw in lines:
        line = raw.strip().lstrip("\ufeff").strip()
        if not line:
            continue
        comment = ""
        if ";" in line:
            code, comment = line.split(";", 1)
            code, comment = code.strip(), comment.strip()
        else:
            code = line
        code = CHECKSUM_RE.sub("", LINENO_RE.sub("", code)).strip()
        if comment:
            found = _trailer_from_comment(comment)
            if found:
                trailer[found[0]] = found[1]
                trailer_by_tool[found[0]] = found[2]
            lm = LAYER_MARKER_RE.match(comment)
            if lm and not comment.upper().startswith("LAYER_COUNT"):
                num = lm.group(1) or lm.group(2)
                if num is not None:
                    current_layer = int(num)
                elif seen_layer_marker or any_extrusion:
                    current_layer += 1
                seen_layer_marker = True
                if not layers_observed - {0} and not any_extrusion:
                    first_layer = current_layer
                layers_observed.add(current_layer)
            section = _category_from_comment(comment, section)
        if not code:
            continue
        m = TOOL_RE.match(code)
        if m:
            new_tool = int(m.group(1))
            if new_tool != tool:
                if tool_explicit or any_extrusion:
                    changes += 1
                    pair_count[(tool, new_tool)] += 1
                    layer_tool_changes[current_layer] += 1
                    prev_tool = tool
                    pending_tool = new_tool
                    # The previous tool's section must not swallow the
                    # new tool's unmarked prime as "model".
                    section = None
                # else: file simply starts on this tool; no change yet
            tool = new_tool
            tool_explicit = True
            continue
        upper = code.upper()
        if re.match(r"M82\b", upper):
            abs_e = True; e_mode_explicit = True; continue
        if re.match(r"M83\b", upper):
            abs_e = False; e_mode_explicit = True; continue
        if re.match(r"G90\b", upper):
            xyz_rel = False
            if not e_mode_explicit:
                abs_e = True
            continue
        if re.match(r"G91\b", upper):
            xyz_rel = True
            if not e_mode_explicit:
                # Files relying on G91 alone use relative E too
                # (Marlin/Klipper semantics); explicit M82/M83 wins.
                abs_e = False
            continue
        if re.match(r"M221\b", upper):
            sm = re.search(r"S(-?\d*\.?\d+)", upper)
            if sm:
                flow = float(sm.group(1)) / 100.0
            continue
        if re.match(r"M200\b", upper):
            dm = re.search(r"D(-?\d*\.?\d+)", upper)
            if dm:
                d = float(dm.group(1))
                volumetric_area = (math.pi * (d / 2) ** 2) if d > 0 else None
            continue
        if re.match(r"M207\b", upper):
            sm = re.search(r"S(-?\d*\.?\d+)", upper)
            if sm:
                fw_retract_len = float(sm.group(1))
            continue
        if re.match(r"M208\b", upper):
            sm = re.search(r"S(-?\d*\.?\d+)", upper)
            if sm:
                fw_unretract_extra = float(sm.group(1))
            continue
        if upper.startswith("G92"):
            for axis, val in PARAM_RE.findall(code):
                axis = axis.upper()
                if axis == "E":
                    e_pos[tool] = float(val)
                elif axis in pos:
                    pos[axis] = float(val)
            continue
        if re.match(r"G0*1[01]\b", upper) and not re.search(r"\bP\d", upper):
            # Firmware retract (G10) / unretract (G11). G10 P<n> is a tool
            # offset definition in RepRapFirmware, not a retraction.
            fw_retract_events += 1
            if fw_retract_len is not None:
                if re.match(r"G0*10\b", upper):
                    length = fw_retract_len * flow
                    extruded[tool] -= length
                    retract_gross += length
                    outstanding_retract[tool] += length
                    any_extrusion = True
                else:
                    length = (fw_retract_len + fw_unretract_extra) * flow
                    extruded[tool] += length
                    any_extrusion = True
                    add_positive(length, xy=False, move_dist=length,
                                 feed=feedrate)
            continue
        m = MOVE_RE.match(code)
        if not m:
            continue
        params = {a.upper(): v for a, v in PARAM_RE.findall(m.group(2))}
        if "F" in params:
            feedrate = float(params["F"])
        start_pos = dict(pos)
        dist2 = 0.0
        known = True
        for axis in ("X", "Y", "Z"):
            if axis in params:
                target = float(params[axis])
                if xyz_rel:
                    dist2 += target ** 2
                    if pos[axis] is not None:
                        pos[axis] += target
                else:
                    if pos[axis] is None:
                        known = False
                    else:
                        dist2 += (target - pos[axis]) ** 2
                    pos[axis] = target
        move_dist = math.sqrt(dist2) if known else 0.0
        if m.group(1) in ("2", "3") and known and start_pos["X"] is not None \
                and start_pos["Y"] is not None and pos["X"] is not None \
                and pos["Y"] is not None:
            # True arc length, not chord, for the waste-time estimate.
            dz = (pos["Z"] - start_pos["Z"]) if (
                pos["Z"] is not None and start_pos["Z"] is not None) else 0.0
            if "I" in params or "J" in params:
                ci = float(params.get("I", 0.0)); cj = float(params.get("J", 0.0))
                radius = math.hypot(ci, cj)
                if radius > 0:
                    a0 = math.atan2(-cj, -ci)
                    a1 = math.atan2(pos["Y"] - (start_pos["Y"] + cj),
                                    pos["X"] - (start_pos["X"] + ci))
                    if m.group(1) == "3":      # CCW
                        sweep = (a1 - a0) % (2 * math.pi)
                    else:                      # CW
                        sweep = (a0 - a1) % (2 * math.pi)
                    if sweep == 0:
                        sweep = 2 * math.pi    # full circle
                    move_dist = math.hypot(radius * sweep, dz)
            elif "R" in params:
                radius = abs(float(params["R"]))
                chord = math.hypot(pos["X"] - start_pos["X"],
                                   pos["Y"] - start_pos["Y"])
                if radius >= chord / 2 and radius > 0:
                    angle = 2 * math.asin(min(1.0, chord / (2 * radius)))
                    if float(params["R"]) < 0:
                        angle = 2 * math.pi - angle
                    move_dist = math.hypot(radius * angle, dz)
        if "E" not in params:
            continue
        e_val = float(params["E"])
        delta = e_val - e_pos[tool] if abs_e else e_val
        if abs_e:
            e_pos[tool] = e_val
        if volumetric_area:
            delta /= volumetric_area
        delta *= flow
        extruded[tool] += delta
        any_extrusion = True
        if delta < 0:
            retract_gross += -delta
            outstanding_retract[tool] += -delta
            continue
        if delta == 0:
            continue
        xy = ("X" in params or "Y" in params)
        if xy and pos["Z"] is not None and not seen_layer_marker:
            if print_z is not None and pos["Z"] > print_z + 0.01:
                layer_changes += 1
                current_layer += 1
                layers_observed.add(current_layer)
            if print_z is None or pos["Z"] != print_z:
                print_z = pos["Z"]
        add_positive(delta, xy=xy,
                     move_dist=move_dist if xy or "Z" in params else delta,
                     feed=feedrate)
    waste_by_tool = defaultdict(float)
    for cat in ("purge", "prime"):
        for t, v in category_by_tool[cat].items():
            waste_by_tool[t] += v
    # Every observed pair is reported, including zero-waste pairs.
    all_pairs = sorted(set(pair_count) | set(pair_waste),
                       key=lambda p: (-pair_waste.get(p, 0.0), p))
    upkeep_layers = [lay for lay in sorted(layer_waste)
                     if lay != first_layer
                     and layer_tool_changes.get(lay, 0) == 0
                     and layer_waste[lay] > 0]
    return {
        "tool_changes": changes,
        "layers_seen": len(layers_observed),
        "layer_markers_seen": seen_layer_marker,
        # Prime-tower upkeep: purge+prime on layers after the first
        # with no tool change. First layer excluded (start prime line
        # is not upkeep). Layer attribution is by marker/Z heuristic.
        "tower_upkeep_mm": round(sum(layer_waste[l] for l in upkeep_layers), 4),
        "tower_upkeep_layers": len(upkeep_layers),
        "waste_mm_by_layer": {str(k): round(v, 4)
                              for k, v in sorted(layer_waste.items())},
        "tool_changes_by_layer": {str(k): v for k, v in
                                  sorted(layer_tool_changes.items())},
        "extruded_mm_by_tool": {str(k): round(v, 4) for k, v in sorted(extruded.items())},
        "category_mm": {c: round(category.get(c, 0.0), 4) for c in CATEGORIES},
        "category_mm_by_tool": {c: {str(k): round(v, 4) for k, v in sorted(category_by_tool[c].items())}
                                for c in CATEGORIES if category_by_tool[c]},
        "retraction_mm_gross": round(retract_gross, 4),
        "unretraction_mm_gross": round(unretract_gross, 4),
        "retraction_net_mm": round(unretract_gross - retract_gross, 4),
        "firmware_retract_events": fw_retract_events,
        "firmware_retract_length_known": fw_retract_len is not None,
        "slicer_trailer_mm": (round(trailer["mm"], 4)
                              if trailer["mm"] is not None else None),
        "slicer_trailer_grams": (round(trailer["grams"], 4)
                                 if trailer["grams"] is not None else None),
        "slicer_trailer_mm_by_tool": (
            [round(v, 4) for v in trailer_by_tool["mm"]]
            if trailer_by_tool["mm"] else None),
        "slicer_trailer_grams_by_tool": (
            [round(v, 4) for v in trailer_by_tool["grams"]]
            if trailer_by_tool["grams"] else None),
        # Back-compat: "purge" totals mean toolchange waste (purge+prime).
        "purge_mm_by_tool": {str(k): round(v, 4) for k, v in sorted(waste_by_tool.items())},
        "pair_purge_mm": {f"T{a}->T{b}": round(pair_waste.get((a, b), 0.0), 4)
                          for (a, b) in all_pairs},
        "pair_changes": {f"T{a}->T{b}": n for (a, b), n in sorted(pair_count.items())},
        "purge_time_s_est": round(waste_time_s, 2),
    }


def grams_for_mm(mm, diameter_mm=1.75, density_g_cm3=1.24):
    area = math.pi * (diameter_mm / 2) ** 2
    return mm * area / 1000.0 * density_g_cm3


def report(stats, diameter_mm=1.75, density_g_cm3=1.24, price_per_kg=None):
    total = sum(stats["extruded_mm_by_tool"].values())
    waste = stats["category_mm"]["purge"] + stats["category_mm"]["prime"]
    grams = grams_for_mm(waste, diameter_mm, density_g_cm3)
    stats = dict(stats)
    stats["schema_version"] = 1
    stats["total_extruded_mm"] = round(total, 4)
    stats["total_grams_est"] = round(
        grams_for_mm(total, diameter_mm, density_g_cm3), 4)
    stats["total_purge_mm"] = round(waste, 4)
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
    trailer_mm = stats.get("slicer_trailer_mm")
    if trailer_mm:
        stats["trailer_delta_mm"] = round(total - trailer_mm, 4)
        stats["trailer_delta_pct"] = round(
            100 * (total - trailer_mm) / trailer_mm, 4)
    else:
        stats["trailer_delta_mm"] = None
        stats["trailer_delta_pct"] = None
    trailer_g = stats.get("slicer_trailer_grams")
    if trailer_g:
        stats["trailer_delta_grams"] = round(
            stats["total_grams_est"] - trailer_g, 4)
        stats["trailer_delta_grams_pct"] = round(
            100 * (stats["total_grams_est"] - trailer_g) / trailer_g, 4)
    else:
        stats["trailer_delta_grams"] = None
        stats["trailer_delta_grams_pct"] = None
    if price_per_kg is not None:
        stats["purge_cost_est"] = round(grams / 1000.0 * price_per_kg, 4)
    # Per-tool trailer delta: catches a misattributed tool even when
    # the grand total happens to match.
    per_tool = stats.get("slicer_trailer_mm_by_tool")
    if per_tool:
        stats["trailer_delta_mm_by_tool"] = {
            f"T{i}": round(stats["extruded_mm_by_tool"].get(str(i), 0.0) - v, 4)
            for i, v in enumerate(per_tool)}
    else:
        stats["trailer_delta_mm_by_tool"] = None
    warnings = []
    if total <= 0:
        warnings.append("no net extrusion found; check the file and "
                        "extrusion mode (M82/M83)")
    if trailer_mm and abs(stats["trailer_delta_pct"]) > 1.0 \
            and abs(stats["trailer_delta_mm"]) > 0.5:
        warnings.append(
            f"slicer trailer delta is {stats['trailer_delta_pct']}%; "
            "the parser may be misreading this file")
    per_tool_delta = stats.get("trailer_delta_mm_by_tool") or {}
    worst_tool = max(per_tool_delta.items(), key=lambda kv: abs(kv[1]),
                     default=None)
    if worst_tool and abs(worst_tool[1]) > 0.5 and not (
            trailer_mm and abs(stats["trailer_delta_pct"]) > 1.0
            and abs(stats["trailer_delta_mm"]) > 0.5):
        # Grand total can match while tools are swapped/misattributed.
        warnings.append(
            f"per-tool trailer delta is {worst_tool[1]} mm on "
            f"{worst_tool[0]} even though the total delta is small; "
            "a tool may be misattributed")
    if total > 0 and not trailer_mm:
        warnings.append("no slicer trailer in file; computed total is "
                        "not cross-checked")
    if stats["category_pct_of_total"]["other"] > 5.0:
        warnings.append(
            f"'other' is {stats['category_pct_of_total']['other']}% of "
            "total; some section markers are probably unrecognised")
    if stats["firmware_retract_events"] \
            and not stats["firmware_retract_length_known"]:
        warnings.append("firmware retraction (G10/G11) without M207 "
                        "length; that filament is not in the totals")
    if total > 0 and abs(stats["retraction_net_mm"]) > max(1.0, 0.01 * total):
        warnings.append(
            f"retraction net is {stats['retraction_net_mm']} mm; "
            "retract/unretract are not paired in this file")
    stats["warnings"] = warnings
    return stats


def compare_stats(a, b):
    """Delta (b - a) between two reports of (ideally) the same print."""
    pairs = sorted(set(a["pair_purge_mm"]) | set(b["pair_purge_mm"]))
    return {
        "total_extruded_mm_delta": round(
            b["total_extruded_mm"] - a["total_extruded_mm"], 4),
        "tool_changes_delta": b["tool_changes"] - a["tool_changes"],
        "category_mm_delta": {
            c: round(b["category_mm"][c] - a["category_mm"][c], 4)
            for c in CATEGORIES},
        "toolchange_waste_mm_delta": round(
            b["toolchange_waste_mm"] - a["toolchange_waste_mm"], 4),
        "tower_upkeep_mm_delta": round(
            b.get("tower_upkeep_mm", 0.0) - a.get("tower_upkeep_mm", 0.0), 4),
        "pair_purge_mm_delta": {
            p: round(b["pair_purge_mm"].get(p, 0.0)
                     - a["pair_purge_mm"].get(p, 0.0), 4) for p in pairs},
    }


def to_csv(stats):
    """Flat CSV: categories, retraction, trailer, then ordered pairs."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "key", "mm", "pct_of_total", "grams_est", "changes", "avg_mm_per_change"])
    for c in CATEGORIES:
        w.writerow(["category", c, stats["category_mm"][c],
                    stats.get("category_pct_of_total", {}).get(c, ""),
                    stats.get("category_grams_est", {}).get(c, ""), "", ""])
    w.writerow(["upkeep", "tower_upkeep_no_change_layers",
                stats.get("tower_upkeep_mm", ""), "", "",
                stats.get("tower_upkeep_layers", ""), ""])
    w.writerow(["retraction", "gross_retract", stats["retraction_mm_gross"], "", "", "", ""])
    w.writerow(["retraction", "gross_unretract", stats["unretraction_mm_gross"], "", "", "", ""])
    if stats.get("slicer_trailer_mm") is not None:
        w.writerow(["trailer", "slicer_filament_used_mm",
                    stats["slicer_trailer_mm"],
                    stats.get("trailer_delta_pct", ""), "", "", ""])
    for pair, mm in stats["pair_purge_mm"].items():
        w.writerow(["pair_waste_purge_plus_prime", pair, mm, "", "",
                    stats["pair_changes"].get(pair, ""),
                    stats.get("pair_avg_purge_mm", {}).get(pair, "")])
    return buf.getvalue()


def open_gcode(path):
    """Open .gcode as text lines; gzip-transparent, bgcode-aware.

    Raises ValueError with a human message for binary input.
    """
    with open(path, "rb") as f:
        head = f.read(8192)
    if head[:2] == b"\x1f\x8b":
        return gzip.open(path, "rt", encoding="utf-8-sig", errors="ignore")
    if b"\x00" in head:
        raise ValueError(
            f"{path} looks like binary G-code (.bgcode); export plain-text "
            ".gcode from your slicer and run Purge Lens on that")
    return open(path, encoding="utf-8-sig", errors="ignore")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit multi-tool G-code extrusion by category.")
    ap.add_argument("gcode", help="path to .gcode file (or - for stdin)")
    ap.add_argument("--json", action="store_true", help="emit JSON to stdout")
    ap.add_argument("--csv", metavar="PATH", help="also write CSV export to PATH (- for stdout)")
    ap.add_argument("--diameter", type=float, default=1.75)
    ap.add_argument("--density", type=float, default=1.24, help="g/cm3 (PLA=1.24)")
    ap.add_argument("--price-per-kg", type=float, default=None)
    ap.add_argument("--compare", metavar="PATH",
                    help="second file; report deltas (compare - main)")
    ap.add_argument("--fail-if-trailer-delta-pct", type=float, default=None,
                    metavar="PCT",
                    help="exit 3 if |trailer delta %%| exceeds PCT "
                         "(or no trailer); for CI/post-processing")
    args = ap.parse_args(argv)
    if args.diameter <= 0 or args.density <= 0:
        ap.error("--diameter and --density must be positive")
    if args.price_per_kg is not None and args.price_per_kg < 0:
        ap.error("--price-per-kg must not be negative")
    if args.json and args.csv == "-":
        ap.error("--json and --csv - both write to stdout; pick one")
    if args.compare and args.csv:
        ap.error("--csv is not supported with --compare; run each file "
                 "separately for CSV export")
    if args.compare == "-" and args.gcode == "-":
        ap.error("stdin can only be read once; pass one file as a path")
    def load(path):
        lines = sys.stdin if path == "-" else open_gcode(path)
        with lines:
            return report(parse(lines), args.diameter, args.density,
                          args.price_per_kg)
    try:
        stats = load(args.gcode)
        other = load(args.compare) if args.compare else None
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if other is not None:
        delta = compare_stats(stats, other)
        compare_fail = False
        if args.fail_if_trailer_delta_pct is not None:
            for st in (stats, other):
                pct = st.get("trailer_delta_pct")
                if pct is None or abs(pct) > args.fail_if_trailer_delta_pct:
                    compare_fail = True
        if args.json:
            print(json.dumps({"a": stats, "b": other, "delta_b_minus_a": delta},
                             indent=2))
        else:
            print(f"Compare (b - a): {args.compare} - {args.gcode}")
            print(f"  total extruded delta:  {delta['total_extruded_mm_delta']} mm")
            print(f"  tool changes delta:    {delta['tool_changes_delta']}")
            for c in CATEGORIES:
                print(f"  {c:<7} delta {delta['category_mm_delta'][c]:>10} mm")
            print(f"  toolchange waste delta: {delta['toolchange_waste_mm_delta']} mm")
            print(f"  tower upkeep delta:     {delta['tower_upkeep_mm_delta']} mm")
            for pair, d in delta["pair_purge_mm_delta"].items():
                if d:
                    print(f"  pair {pair}: {d} mm")
        return 3 if compare_fail else 0
    fail = False
    if args.fail_if_trailer_delta_pct is not None:
        pct = stats.get("trailer_delta_pct")
        fail = pct is None or abs(pct) > args.fail_if_trailer_delta_pct
    if args.csv:
        text = to_csv(stats)
        if args.csv == "-":
            print(text, end="")
        else:
            try:
                with open(args.csv, "w", encoding="utf-8", newline="") as f:
                    f.write(text)
            except OSError as exc:
                print(f"error: cannot write CSV: {exc}", file=sys.stderr)
                return 2
    if args.json:
        print(json.dumps(stats, indent=2))
        return 3 if fail else 0
    if args.csv == "-":
        return 3 if fail else 0
    print(f"Tool changes:        {stats['tool_changes']}")
    print(f"Total extruded:      {stats['total_extruded_mm']} mm (net, "
          f"~{stats['total_grams_est']} g)")
    for c in CATEGORIES:
        print(f"  {c:<7} {stats['category_mm'][c]:>10} mm  "
              f"({stats['category_pct_of_total'][c]}%, ~{stats['category_grams_est'][c]} g)")
    print(f"Retraction gross:    {stats['retraction_mm_gross']} mm "
          f"(unretract {stats['unretraction_mm_gross']} mm, net {stats['retraction_net_mm']} mm)")
    print(f"Toolchange waste:    {stats['toolchange_waste_mm']} mm purge+prime "
          f"({stats['purge_pct_of_total']}% of total, ~{stats['purge_grams_est']} g)")
    print(f"Avg waste / change:  {stats['avg_purge_per_change_mm']} mm")
    print(f"Layers seen:         {stats['layers_seen']}"
          f"{' (layer markers)' if stats['layer_markers_seen'] else ' (from Z levels)'}; "
          f"tower upkeep {stats['tower_upkeep_mm']} mm on "
          f"{stats['tower_upkeep_layers']} no-change layer(s)")
    print(f"Waste time (est):    {stats['purge_time_s_est']} s")
    if stats["slicer_trailer_mm"] is not None:
        print(f"Slicer trailer:      {stats['slicer_trailer_mm']} mm; computed "
              f"delta {stats['trailer_delta_mm']} mm "
              f"({stats['trailer_delta_pct']}%)")
    if stats["slicer_trailer_grams"] is not None:
        print(f"Slicer trailer:      {stats['slicer_trailer_grams']} g; computed "
              f"delta {stats['trailer_delta_grams']} g "
              f"({stats['trailer_delta_grams_pct']}%, at your diameter/density)")
    if stats["firmware_retract_events"] and not stats["firmware_retract_length_known"]:
        print(f"Note: {stats['firmware_retract_events']} firmware retract "
              "event(s) (G10/G11) with no M207 length in file; their "
              "filament is not in the totals above")
    if "purge_cost_est" in stats:
        print(f"Waste cost (est):    {stats['purge_cost_est']} (at your --price-per-kg)")
    if stats.get("trailer_delta_mm_by_tool"):
        worst = max(stats["trailer_delta_mm_by_tool"].items(),
                    key=lambda kv: abs(kv[1]))
        print(f"Trailer per tool:    deltas {stats['trailer_delta_mm_by_tool']} "
              f"(worst {worst[0]} {worst[1]} mm)")
    for warning in stats.get("warnings", []):
        print(f"Warning: {warning}")
    if stats["top_pair"]:
        print(f"Top pair:            {stats['top_pair']} = "
              f"{stats['top_pair_share_of_purge_pct']}% of toolchange waste")
    print("Pairs (from->to: purge+prime mm, avg mm/change, N changes):")
    for pair, mm in list(stats["pair_purge_mm"].items())[:12]:
        print(f"  {pair}: {mm} mm total, {stats['pair_avg_purge_mm'].get(pair, 0)} mm/change "
              f"over {stats['pair_changes'].get(pair, 0)} changes")
    return 3 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())

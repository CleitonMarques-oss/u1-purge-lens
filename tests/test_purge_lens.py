"""Mathematical fixtures: every expected value hand-computed below.

Fixture print (relative M83 and absolute M82 versions must agree exactly):
  skirt 3.0 | model T0 10.0 | retract 0.8 + unretract 0.8 (net 0)
  toolchange prime (CP TOOLCHANGE) 4.0 | explicit FLUSH purge 2.0
  model T1 6.0 | wipe-tower prime 1.5
  => total net 26.5; purge 2.0; prime 5.5; skirt 3.0; model 16.0;
     waste purge+prime 7.5; pair T0->T1 6.0 (tower upkeep 1.5 is NOT
     attributed to a pair); retract gross 0.8, unretract gross 0.8.
Grams: 1000 mm of 1.75 mm PLA (1.24 g/cm3)
  = pi*(0.875)^2 mm2 * 1000 mm / 1000 * 1.24 = 2.9825 g (4 dp).
"""
import csv
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from purge_lens import parse, report, to_csv, grams_for_mm, main, compare_stats  # noqa: E402

HERE = os.path.dirname(__file__)
SAMPLE = os.path.join(HERE, "..", "sample_multitool.gcode")
DEMO = os.path.join(HERE, "..", "demo_4tool_synthetic.gcode")
FIX = os.path.join(HERE, "fixtures")


def load(name):
    with open(os.path.join(FIX, name)) as f:
        return report(parse(f))


def test_fixture_relative_hand_computed():
    s = load("categories_relative.gcode")
    assert s["tool_changes"] == 1
    assert s["total_extruded_mm"] == 26.5, s
    assert s["category_mm"] == {"purge": 2.0, "prime": 5.5, "skirt": 3.0,
                                "support": 0.0, "model": 16.0,
                                "other": 0.0}, s
    assert s["toolchange_waste_mm"] == 7.5
    assert s["pair_purge_mm"] == {"T0->T1": 6.0}, s
    assert s["retraction_mm_gross"] == 0.8
    assert s["unretraction_mm_gross"] == 0.8
    assert s["retraction_net_mm"] == 0.0
    # invariant: paired retraction => categories sum to net total
    assert abs(sum(s["category_mm"].values()) - s["total_extruded_mm"]) < 1e-9


def test_fixture_absolute_equals_relative():
    a, r = load("categories_absolute.gcode"), load("categories_relative.gcode")
    for k in ("tool_changes", "total_extruded_mm", "category_mm",
              "pair_purge_mm", "retraction_mm_gross", "unretraction_mm_gross"):
        assert a[k] == r[k], (k, a, r)


def test_grams_formula():
    assert abs(grams_for_mm(1000.0) - 2.9825) < 0.0001
    assert abs(grams_for_mm(0.0)) == 0.0
    # diameter scaling is quadratic: 3.0mm vs 1.5mm => 4x area
    assert abs(grams_for_mm(100, 3.0) / grams_for_mm(100, 1.5) - 4.0) < 1e-9


def test_sample_is_prime_not_purge():
    # CP TOOLCHANGE extrusion on a multi-head machine is priming.
    with open(SAMPLE) as f:
        s = report(parse(f))
    assert s["tool_changes"] == 2 and s["total_extruded_mm"] == 47.0
    assert s["category_mm"]["prime"] == 6.0
    assert s["category_mm"]["purge"] == 0.0
    assert s["category_mm"]["model"] == 41.0
    assert s["pair_purge_mm"] == {"T0->T1": 4.0, "T1->T0": 2.0}
    assert s["top_pair"] == "T0->T1"
    assert abs(s["top_pair_share_of_purge_pct"] - 66.6667) < 0.001


def test_unpaired_retraction_invariant():
    # model 10, retract 0.8 never repaid: net total 9.2, categories 10.0
    g = ["M83", "T0", ";TYPE:Outer wall", "G1 X10 E10 F1500", "G1 E-0.8"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 9.2, s
    assert s["category_mm"]["model"] == 10.0, s
    assert s["retraction_net_mm"] == -0.8, s
    assert abs(sum(s["category_mm"].values())
               - (s["total_extruded_mm"] + 0.8)) < 1e-9


def test_unretract_not_counted_as_category():
    g = ["M83", "T0", ";TYPE:Outer wall", "G1 X10 E10 F1500",
         "G1 E-0.8", "G1 X20 F3000", "G1 E0.8", "G1 X30 E5"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 15.0 and s["category_mm"]["model"] == 15.0, s


def test_csv_export_rows():
    s = load("categories_relative.gcode")
    rows = list(csv.DictReader(io.StringIO(to_csv(s))))
    cats = {r["key"]: float(r["mm"]) for r in rows if r["section"] == "category"}
    assert cats == {"purge": 2.0, "prime": 5.5, "skirt": 3.0,
                    "support": 0.0, "model": 16.0, "other": 0.0}, rows
    pair = [r for r in rows if r["section"].startswith("pair_")][0]
    assert pair["key"] == "T0->T1" and float(pair["mm"]) == 6.0
    assert int(pair["changes"]) == 1 and float(pair["avg_mm_per_change"]) == 6.0


def test_small_xy_after_change_is_model():
    g = ["M83", "T0", "G1 X10 E10 F1500", "T1", "G1 E3 F300",
         "G1 X12 Y10 E0.5", "G1 X14 Y10 E0.5"]
    s = report(parse(g))
    assert s["category_mm"]["prime"] == 3.0, s   # unmarked E-only heuristic
    assert s["category_mm"]["model"] == 11.0, s


def test_lowercase_and_arc():
    g = ["m83", "t0", "g1 x10 e10 f1500", "t1", "g1 e2 f300",
         "g2 x20 y10 i5 j0 e4"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 16.0 and s["category_mm"]["prime"] == 2.0, s


def test_cost_only_with_user_price():
    with open(SAMPLE) as f:
        assert "purge_cost_est" not in report(parse(f))
    with open(SAMPLE) as f:
        s = report(parse(f), price_per_kg=20)
    # 6mm waste = 0.017895 g; cost = 0.017895/1000*20 = 0.000358 -> 0.0004
    assert s["purge_cost_est"] == 0.0004, s


def test_empty_no_crash():
    s = report(parse([]))
    assert s["tool_changes"] == 0 and s["top_pair"] is None
    assert sum(s["category_mm"].values()) == 0.0


def test_demo_synthetic_hand_computed():
    # Generator docstring arithmetic: skirt 12, support 360, model 16200,
    # prime 3648/164 changes, retract 144/144, total 20220, trailer delta 0.
    with open(DEMO) as f:
        s = report(parse(f))
    assert s["tool_changes"] == 164 and s["total_extruded_mm"] == 20220.0, s
    assert s["category_mm"] == {"purge": 0.0, "prime": 3648.0, "skirt": 12.0,
                                "support": 360.0, "model": 16200.0,
                                "other": 0.0}, s
    assert s["retraction_mm_gross"] == 144.0
    assert s["unretraction_mm_gross"] == 144.0
    assert s["slicer_trailer_mm"] == 20220.0 and s["trailer_delta_pct"] == 0.0
    assert s["pair_purge_mm"]["T0->T1"] == 1140.0
    assert s["pair_avg_purge_mm"]["T1->T0"] == 12.0
    # 60 LAYER_CHANGE markers; every layer has a change => upkeep 0.
    assert s["layers_seen"] == 60 and s["layer_markers_seen"] is True, s
    assert s["tower_upkeep_mm"] == 0.0 and s["tower_upkeep_layers"] == 0, s
    assert s["warnings"] == [], s


def test_no_tool_command_assumes_t0():
    # Single-tool files often have no T at all; printer powers on at T0.
    g = ["M83", ";TYPE:Skirt", "G1 X5 E3 F1500",
         ";TYPE:Outer wall", "G1 X20 E10"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 13.0 and s["tool_changes"] == 0, s
    assert s["category_mm"]["skirt"] == 3.0
    assert s["category_mm"]["model"] == 10.0


def test_file_starting_on_t1_is_not_a_change():
    g = ["M83", "T1", "G1 X10 E10 F1500", "T0", "G1 E2 F300",
         "G1 X20 E10 F1500"]
    s = report(parse(g))
    assert s["tool_changes"] == 1 and s["pair_purge_mm"] == {"T1->T0": 2.0}, s


def test_g01_g00_and_checksum_lines():
    g = ["M83", "T0", "G01 X10 E10 F1500", "G00 X20",
         "N7 G1 X30 E5*99"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 15.0, s
    assert s["category_mm"]["model"] == 15.0


def test_section_end_markers_clear():
    # FLUSH END must end the purge section; model after it is model.
    g = ["M83", "T0", "; FLUSH START", "G1 E2 F300", "; FLUSH END",
         "G1 X10 E10 F1500", "G1 X20 E10"]
    s = report(parse(g))
    assert s["category_mm"]["purge"] == 2.0, s
    assert s["category_mm"]["model"] == 20.0, s


def test_config_dump_never_classifies():
    g = ["M83", "T0", "; flush_volumes = 38,12", "G1 X10 E10 F1500",
         "; prime_tower_width = 60", "G1 X20 E10"]
    s = report(parse(g))
    assert s["category_mm"]["model"] == 20.0, s
    assert s["toolchange_waste_mm"] == 0.0


def test_support_category():
    g = ["M83", "T0", ";TYPE:Support", "G1 X10 E7 F1500",
         ";TYPE:Support interface", "G1 X15 E1",
         ";TYPE:Outer wall", "G1 X20 E10"]
    s = report(parse(g))
    assert s["category_mm"]["support"] == 8.0, s
    assert s["category_mm"]["model"] == 10.0


def test_bom_does_not_break_m83():
    g = ["\ufeffM83", "T0", "G1 X10 E10 F1500", "G1 X20 E10"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 20.0, s


def test_zhop_does_not_close_change_window():
    g = ["M83", "T0", "G1 Z0.2 F1200", "G1 X10 E10 F1500", "T1",
         "G1 Z0.6 F1200", "G1 E4 F300", "G1 X20 E10 F1500"]
    s = report(parse(g))
    assert s["category_mm"]["prime"] == 4.0, s
    assert s["pair_purge_mm"] == {"T0->T1": 4.0}


def test_zero_waste_pair_is_reported():
    g = ["M83", "T0", "G1 X10 E10 F1500", "T1", "G1 X20 E10 F1500",
         "T0", "G1 E2 F300", "G1 X30 E10 F1500"]
    s = report(parse(g))
    assert s["pair_purge_mm"] == {"T1->T0": 2.0, "T0->T1": 0.0}, s
    assert s["pair_avg_purge_mm"]["T0->T1"] == 0.0


def test_trailer_cross_check_orca_style():
    # Per-tool mm list sums to 10.0; wipe-tower trailer must not win.
    g = ["M83", "T0", "G1 X10 E10 F1500",
         "; filament used [mm] = 6.0, 4.0",
         "; total filament used [g] = 0.03",
         "; total filament used for wipe tower [g] = 0.01"]
    s = report(parse(g))
    assert s["slicer_trailer_mm"] == 10.0 and s["trailer_delta_pct"] == 0.0, s
    assert s["slicer_trailer_grams"] == 0.03, s


def test_trailer_cross_check_cura_style_and_mismatch():
    g = ["M83", "T0", "G1 X10 E10 F1500", ";Filament used: 0.02m"]
    s = report(parse(g))
    assert s["slicer_trailer_mm"] == 20.0, s
    assert s["trailer_delta_mm"] == -10.0 and s["trailer_delta_pct"] == -50.0


def test_firmware_retraction_g10_g11():
    g = ["M83", "T0", "M207 S0.8 F1800", "G1 X10 E10 F1500", "G10",
         "G1 X20 F3000", "G11", "G1 X30 E5 F1500"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 15.0, s
    assert s["retraction_mm_gross"] == 0.8
    assert s["unretraction_mm_gross"] == 0.8
    assert s["firmware_retract_length_known"] is True


def test_firmware_retraction_unknown_length_flagged():
    g = ["M83", "T0", "G1 X10 E10 F1500", "G10", "G11", "G1 X30 E5 F1500"]
    s = report(parse(g))
    assert s["firmware_retract_events"] == 2, s
    assert s["firmware_retract_length_known"] is False
    assert s["total_extruded_mm"] == 15.0


def test_flow_and_volumetric():
    # M221 S50 halves actual filament; M200 D1.75: 24.0528 mm3 = 10 mm
    # of 1.75 filament (area pi*0.875^2 = 2.40528 mm2).
    s = report(parse(["M83", "T0", "M221 S50", "G1 X10 E10 F1500"]))
    assert s["total_extruded_mm"] == 5.0, s
    s = report(parse(["M83", "T0", "M200 D1.75", "G1 X10 E24.0528 F1500"]))
    assert abs(s["total_extruded_mm"] - 10.0) < 0.001, s


def test_waste_time_uses_move_distance():
    # 100 mm XY tower move at F1500 mm/min = 4.0 s, whatever E does.
    g = ["M83", "T0", "G1 X0 Y0 F1500", "; WIPE_TOWER_START",
         "G1 X100 Y0 E1.5 F1500", "; WIPE_TOWER_END"]
    s = report(parse(g))
    assert s["purge_time_s_est"] == 4.0, s


def test_gzip_input_and_binary_rejection(tmp_path=None):
    import gzip
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        gz = os.path.join(d, "print.gcode.gz")
        with gzip.open(gz, "wt") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n")
        assert main(["--json", gz]) == 0
        bg = os.path.join(d, "print.bgcode")
        with open(bg, "wb") as f:
            f.write(b"GCDE\x00\x01\x02binary")
        assert main([bg]) == 2
        assert main([os.path.join(d, "missing.gcode")]) == 2


def test_prime_after_model_section_not_swallowed():
    # Regression: model section persisted across T1, prime counted model.
    g = ["M83", "T0", ";TYPE:Outer wall", "G1 X10 E10 F1500", "T1",
         "G1 E4 F300", "G1 X20 E10 F1500"]
    s = report(parse(g))
    assert s["category_mm"]["prime"] == 4.0, s
    assert s["category_mm"]["model"] == 20.0, s
    assert s["pair_purge_mm"] == {"T0->T1": 4.0}, s


def test_wipe_start_block_is_prime():
    g = ["M83", "T0", "G1 X10 E10 F1500", "; WIPE_START",
         "G1 X20 E3 F1500", "; WIPE_END", "G1 X30 E10"]
    s = report(parse(g))
    assert s["category_mm"]["prime"] == 3.0, s
    assert s["category_mm"]["model"] == 20.0, s


def test_bambu_feature_sections_transition():
    # FEATURE: Outer wall after prime tower must close the prime section.
    g = ["M83", "T0", "; FEATURE: Outer wall", "G1 X10 E10 F1500",
         "; FEATURE: Prime tower", "G1 X20 E3 F1500",
         "; FEATURE: Support", "G1 X25 E2",
         "; FEATURE: Outer wall", "G1 X30 E10"]
    s = report(parse(g))
    assert s["category_mm"]["model"] == 20.0, s
    assert s["category_mm"]["prime"] == 3.0, s
    assert s["category_mm"]["support"] == 2.0, s


def test_simplify3d_feature_sections():
    g = ["M83", "T0", "; feature skirt", "G1 X5 E3 F1500",
         "; feature support", "G1 X10 E7",
         "; feature prime pillar", "G1 X15 E2",
         "; feature ooze shield", "G1 X18 E1",
         "; feature outer perimeter", "G1 X20 E10"]
    s = report(parse(g))
    assert s["category_mm"] == {"purge": 0.0, "prime": 2.0, "skirt": 4.0,
                                "support": 7.0, "model": 10.0,
                                "other": 0.0}, s


def test_ideamaker_printing_sections():
    g = ["M83", "T0", ";PRINTING: SKIRT", "G1 X5 E3 F1500",
         ";PRINTING: SUPPORT", "G1 X10 E7",
         ";PRINTING: WIPE_TOWER", "G1 X15 E2",
         ";PRINTING: OUTER_SHELL", "G1 X20 E10"]
    s = report(parse(g))
    assert s["category_mm"]["skirt"] == 3.0, s
    assert s["category_mm"]["support"] == 7.0, s
    assert s["category_mm"]["prime"] == 2.0, s
    assert s["category_mm"]["model"] == 10.0, s


def test_tower_upkeep_no_change_layers():
    # L1: model 10 + start prime 5 (first layer, NOT upkeep).
    # L2: tower prime 1.5, no change => upkeep. L3: change + prime 4.
    # L4: tower prime 2.5, no change => upkeep. Upkeep = 4.0 / 2 layers.
    g = ["M83", "T0", ";LAYER_CHANGE", ";TYPE:Prime line",
         "G1 X5 E5 F1500", ";TYPE:Outer wall", "G1 X10 E10",
         ";LAYER_CHANGE", "; WIPE_TOWER_START", "G1 X20 E1.5 F1500",
         "; WIPE_TOWER_END", ";TYPE:Outer wall", "G1 X30 E10",
         ";LAYER_CHANGE", "T1", "G1 E4 F300",
         ";TYPE:Outer wall", "G1 X40 E10",
         ";LAYER_CHANGE", "; WIPE_TOWER_START", "G1 X50 E2.5 F1500",
         "; WIPE_TOWER_END", ";TYPE:Outer wall", "G1 X60 E10"]
    s = report(parse(g))
    assert s["layers_seen"] == 4 and s["layer_markers_seen"] is True, s
    assert s["tower_upkeep_mm"] == 4.0, s
    assert s["tower_upkeep_layers"] == 2, s
    assert s["category_mm"]["prime"] == 13.0, s
    assert s["pair_purge_mm"] == {"T0->T1": 4.0}, s


def test_cura_layer_numbers():
    g = ["M83", "T0", ";LAYER:0", "G1 X10 E10 F1500",
         ";LAYER:1", ";TYPE:Prime tower", "G1 X20 E2 F1500",
         ";TYPE:Outer wall", "G1 X30 E10"]
    s = report(parse(g))
    assert s["layers_seen"] == 2, s
    assert s["tower_upkeep_mm"] == 2.0 and s["tower_upkeep_layers"] == 1, s


def test_per_tool_trailer_delta():
    # Computed T0=10 T1=6; trailer says 10 / 4 => T1 delta +2, total +2.
    g = ["M83", "T0", "G1 X10 E10 F1500", "T1", "G1 X20 E6 F1500",
         "; filament used [mm] = 10.0, 4.0"]
    s = report(parse(g))
    assert s["slicer_trailer_mm_by_tool"] == [10.0, 4.0], s
    assert s["trailer_delta_mm_by_tool"] == {"T0": 0.0, "T1": 2.0}, s
    assert any("trailer delta" in w for w in s["warnings"]), s


def test_arc_waste_time_uses_arc_length():
    # Semicircle r=10: arc pi*10=31.416 mm at F1500 => 1.26 s (chord 0.8).
    g = ["M83", "T0", "G1 X0 Y0 F1500", "; WIPE_TOWER_START",
         "G2 X20 Y0 I10 J0 E1 F1500"]
    s = report(parse(g))
    assert s["purge_time_s_est"] == 1.26, s


def test_g91_alone_means_relative_e_but_m83_wins():
    s = report(parse(["G91", "T0", "G1 X10 E10 F1500", "G1 X10 E10"]))
    assert s["total_extruded_mm"] == 20.0, s
    # Explicit M83 first: later G90 (XYZ) must not flip E to absolute.
    s = report(parse(["M83", "G90", "T0", "G1 X10 E10 F1500",
                      "G1 X20 E10"]))
    assert s["total_extruded_mm"] == 20.0, s


def test_warnings_diagnose_mismatch_and_other():
    g = ["M83", "T0", "G1 X10 E10 F1500", "G1 E5 F300",
         "; filament used [mm] = 30.0"]
    s = report(parse(g))
    # E-only 5 with no section/change => other 5/15 = 33% + trailer -50%.
    assert s["category_mm"]["other"] == 5.0, s
    assert any("trailer delta" in w for w in s["warnings"]), s
    assert any("'other'" in w for w in s["warnings"]), s


def test_compare_stats_delta():
    a = report(parse(["M83", "T0", "G1 X10 E10 F1500", "T1",
                      "G1 E4 F300", "G1 X20 E10 F1500"]))
    b = report(parse(["M83", "T0", "G1 X10 E10 F1500", "T1",
                      "G1 E2 F300", "G1 X20 E10 F1500"]))
    d = compare_stats(a, b)
    assert d["category_mm_delta"]["prime"] == -2.0, d
    assert d["toolchange_waste_mm_delta"] == -2.0, d
    assert d["total_extruded_mm_delta"] == -2.0, d
    assert d["pair_purge_mm_delta"] == {"T0->T1": -2.0}, d
    assert d["tool_changes_delta"] == 0, d


def test_fail_if_trailer_delta_exit_code():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ok = os.path.join(d, "ok.gcode")
        bad = os.path.join(d, "bad.gcode")
        with open(ok, "w") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n"
                    "; filament used [mm] = 10.0\n")
        with open(bad, "w") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n"
                    "; filament used [mm] = 20.0\n")
        assert main(["--fail-if-trailer-delta-pct", "1", ok]) == 0
        assert main(["--fail-if-trailer-delta-pct", "1", bad]) == 3
        assert main([ok, "--compare", bad]) == 0


def test_bambu_change_layer_and_header_trailer():
    # Bambu Studio dialect: "; CHANGE_LAYER" (not LAYER_CHANGE),
    # "; FEATURE:" sections, header trailer with colon + per-filament
    # values. Hand-computed: model 10+10+10=30, prime 5+7=12, total 42;
    # trailer length 30+12=42 (delta 0), weight 0.09+0.04=0.13 g.
    # Layers 1..3, no tool change => upkeep = prime on layers 2+3 = 12.
    g = ["; total filament length [mm] : 30.00, 12.00",
         "; total filament weight [g] : 0.09, 0.04",
         "M83", "T0",
         "; CHANGE_LAYER", "; FEATURE: Outer wall", "G1 X10 Y0 E10 F1500",
         "; CHANGE_LAYER", "; FEATURE: Prime tower", "G1 X10 Y10 E5 F1500",
         "; FEATURE: Outer wall", "G1 X20 Y10 E10 F1500",
         "; CHANGE_LAYER", "; FEATURE: Prime tower", "G1 X20 Y20 E7 F1500",
         "; FEATURE: Outer wall", "G1 X30 Y20 E10 F1500"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 42.0, s
    assert s["category_mm"]["prime"] == 12.0, s
    assert s["category_mm"]["model"] == 30.0, s
    assert s["layers_seen"] == 3 and s["layer_markers_seen"], s
    assert s["tower_upkeep_mm"] == 12.0 and s["tower_upkeep_layers"] == 2, s
    assert s["slicer_trailer_mm"] == 42.0, s
    assert s["slicer_trailer_mm_by_tool"] == [30.0, 12.0], s
    assert s["slicer_trailer_grams"] == 0.13, s
    assert s["trailer_delta_mm"] == 0.0, s


def test_per_tool_trailer_warning_when_total_matches():
    # Computed T0=15 T1=5, trailer 10/10: total delta 0 hides a swap.
    g = ["M83", "T0", "G1 X10 E15 F1500", "T1", "G1 X20 E5 F1500",
         "; filament used [mm] = 10.0, 10.0"]
    s = report(parse(g))
    assert s["trailer_delta_mm"] == 0.0, s
    assert s["trailer_delta_mm_by_tool"] == {"T0": 5.0, "T1": -5.0}, s
    assert any("per-tool trailer delta" in w for w in s["warnings"]), s


def test_longer_m_codes_do_not_flip_extrusion_mode():
    # M820/M830/G900 are not M82/M83/G90: relative E must stay relative.
    g = ["M83", "T0", "G1 X10 E10 F1500", "M820", "G1 X20 E5 F1500",
         "M830", "G900", "G1 X30 E5 F1500"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 20.0, s
    assert s["retraction_mm_gross"] == 0.0, s


def test_compare_honours_fail_if_and_rejects_csv():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ok = os.path.join(d, "ok.gcode"); bad = os.path.join(d, "bad.gcode")
        with open(ok, "w") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n"
                    "; filament used [mm] = 10.0\n")
        with open(bad, "w") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n"
                    "; filament used [mm] = 20.0\n")
        # fail-if applies to either side of a compare (was silently 0).
        assert main([ok, "--compare", ok,
                     "--fail-if-trailer-delta-pct", "1"]) == 0
        assert main([ok, "--compare", bad,
                     "--fail-if-trailer-delta-pct", "1"]) == 3
        # --csv with --compare is an explicit error, not silent ignore.
        try:
            main([ok, "--compare", bad, "--csv", os.path.join(d, "x.csv")])
            raise AssertionError("expected SystemExit")
        except SystemExit as exc:
            assert exc.code == 2, exc


def test_csv_unwritable_path_is_clean_error():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ok = os.path.join(d, "ok.gcode")
        with open(ok, "w") as f:
            f.write("M83\nT0\nG1 X10 E10 F1500\n")
        missing_dir = os.path.join(d, "nope", "out.csv")
        assert main([ok, "--csv", missing_dir]) == 2


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
    print("OK")

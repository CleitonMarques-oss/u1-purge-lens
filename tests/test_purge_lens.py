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
from purge_lens import parse, report, to_csv, grams_for_mm  # noqa: E402

HERE = os.path.dirname(__file__)
SAMPLE = os.path.join(HERE, "..", "sample_multitool.gcode")
FIX = os.path.join(HERE, "fixtures")


def load(name):
    with open(os.path.join(FIX, name)) as f:
        return report(parse(f))


def test_fixture_relative_hand_computed():
    s = load("categories_relative.gcode")
    assert s["tool_changes"] == 1
    assert s["total_extruded_mm"] == 26.5, s
    assert s["category_mm"] == {"purge": 2.0, "prime": 5.5, "skirt": 3.0,
                                "model": 16.0, "other": 0.0}, s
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
                    "model": 16.0, "other": 0.0}, rows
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


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
    print("OK")

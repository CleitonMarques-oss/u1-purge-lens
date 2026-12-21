import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from purge_lens import parse, report  # noqa: E402

SAMPLE = os.path.join(os.path.dirname(__file__), "..", "sample_multitool.gcode")


def test_sample_counts():
    with open(SAMPLE) as f:
        s = report(parse(f))
    assert s["tool_changes"] == 2
    assert s["pair_changes"] == {"T0->T1": 1, "T1->T0": 1}
    assert s["total_purge_mm"] == 6.0          # 2.5+1.5 (T0->T1) + 2.0 (T1->T0)
    assert s["total_extruded_mm"] == 47.0
    assert s["pair_purge_mm"] == {"T0->T1": 4.0, "T1->T0": 2.0}


def test_relative_extrusion():
    g = ["M83", "T0", "G1 X10 E10 F1500", "; CP TOOLCHANGE START", "T1",
         "G1 E4 F300", "; CP TOOLCHANGE END", ";TYPE:Outer wall",
         "G1 X20 E10 F1500"]
    s = report(parse(g))
    assert s["tool_changes"] == 1
    assert s["total_purge_mm"] == 4.0
    assert s["pair_purge_mm"] == {"T0->T1": 4.0}
    assert s["avg_purge_per_change_mm"] == 4.0


def test_retraction_not_double_counted():
    # retract -0.8 / unretract +0.8 net to zero; only the 10mm print counts
    g = ["M83", "T0", "G1 X10 E10 F1500", "G1 E-0.8", "G1 X20 F3000",
         "G1 E0.8", "G1 X30 E5"]
    s = report(parse(g))
    assert s["total_extruded_mm"] == 15.0, s
    assert s["total_purge_mm"] == 0.0, s


def test_small_xy_after_change_is_printing_not_purge():
    g = ["M83", "T0", "G1 X10 E10 F1500", "T1", "G1 E3 F300",
         "G1 X12 Y10 E0.5", "G1 X14 Y10 E0.5", "G1 X16 Y10 E0.5"]
    s = report(parse(g))
    assert s["total_purge_mm"] == 3.0, s  # E-only purge only
    assert s["pair_purge_mm"] == {"T0->T1": 3.0}, s


def test_lowercase_and_arc_moves():
    g = ["m83", "t0", "g1 x10 e10 f1500", "t1", "g1 e2 f300",
         "g2 x20 y10 i5 j0 e4"]
    s = report(parse(g))
    assert s["tool_changes"] == 1, s
    assert s["total_extruded_mm"] == 16.0, s
    assert s["total_purge_mm"] == 2.0, s


if __name__ == "__main__":
    test_sample_counts()
    test_relative_extrusion()
    test_retraction_not_double_counted()
    test_small_xy_after_change_is_printing_not_purge()
    test_lowercase_and_arc_moves()
    print("OK")

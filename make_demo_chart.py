#!/usr/bin/env python3
"""Render demo_chart_synthetic.png from the SYNTHETIC demo file.

Optional visual companion (matplotlib); purge_lens.py itself is
zero-dependency. Every number in the chart comes from running the real
parser on demo_4tool_synthetic.gcode, and the image is labeled
SYNTHETIC in the title, watermark and footer: the demo's per-pair prime
values are invented to exercise pair attribution, not a U1 prediction.
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from purge_lens import parse, report, CATEGORIES  # noqa: E402

BG, FG, MUTED = "#101418", "#e8edf2", "#9aa7b4"
COLORS = {"purge": "#e4572e", "prime": "#f2a541", "skirt": "#7fb069",
          "support": "#bc6c25", "model": "#4ea5d9", "other": "#8d99ae"}


def main():
    with open("demo_4tool_synthetic.gcode") as f:
        s = report(parse(f))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16, 9), facecolor=BG)
    fig.suptitle("U1 Purge Lens — where did the filament go?\n"
                 "SYNTHETIC demo file (invented values, not a real U1 print)",
                 color=FG, fontsize=19, fontweight="bold", y=0.97)

    cats = [c for c in CATEGORIES if s["category_mm"][c] > 0]
    vals = [s["category_mm"][c] for c in cats]
    bars = ax1.barh(cats[::-1], vals[::-1],
                    color=[COLORS[c] for c in cats[::-1]])
    ax1.set_title(f"Category split — {s['total_extruded_mm']:,.0f} mm net, "
                  f"{s['tool_changes']} tool changes", color=FG, fontsize=14)
    ax1.set_xlabel("filament (mm)", color=MUTED)
    for bar, c in zip(bars, cats[::-1]):
        ax1.text(bar.get_width() + 250, bar.get_y() + bar.get_height() / 2,
                 f"{s['category_mm'][c]:,.0f} mm "
                 f"({s['category_pct_of_total'][c]:.1f}%)",
                 color=FG, va="center", fontsize=12)
    ax1.set_xlim(0, max(vals) * 1.38)

    pairs = sorted(s["pair_avg_purge_mm"].items(), key=lambda kv: kv[1])
    bars = ax2.barh([p for p, _ in pairs], [v for _, v in pairs],
                    color="#f2a541")
    ax2.set_title("Toolchange prime per ordered pair (avg mm/change)\n"
                  "direction matters — in this synthetic file",
                  color=FG, fontsize=14)
    ax2.set_xlabel("avg prime mm per change (synthetic)", color=MUTED)
    for bar, (pair, v) in zip(bars, pairs):
        ax2.text(bar.get_width() + 0.7, bar.get_y() + bar.get_height() / 2,
                 f"{v:.0f} mm x{s['pair_changes'][pair]}",
                 color=FG, va="center", fontsize=12)
    ax2.set_xlim(0, max(v for _, v in pairs) * 1.32)

    for ax in (ax1, ax2):
        ax.set_facecolor(BG)
        ax.tick_params(colors=FG, labelsize=12)
        for spine in ax.spines.values():
            spine.set_color(MUTED)
        ax.grid(axis="x", color="#2a323b", linewidth=0.7)
        ax.set_axisbelow(True)
    fig.text(0.5, 0.045,
             f"Retraction gross {s['retraction_mm_gross']:.0f} mm / unretract "
             f"{s['unretraction_mm_gross']:.0f} mm (net 0)  ·  trailer "
             f"cross-check delta {s['trailer_delta_pct']:.1f}%  ·  "
             "AI-assisted, not yet validated on real U1 files or hardware",
             color=MUTED, ha="center", fontsize=12)
    fig.text(0.5, 0.5, "SYNTHETIC", color="#ffffff", alpha=0.07,
             fontsize=110, fontweight="bold", ha="center", va="center",
             rotation=18)
    fig.tight_layout(rect=(0, 0.07, 1, 0.90))
    fig.savefig("demo_chart_synthetic.png", dpi=100, facecolor=BG)
    print("wrote demo_chart_synthetic.png")


if __name__ == "__main__":
    main()

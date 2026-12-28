"""The two charts in the README, drawn from results/results.json.

  python3 make_charts.py
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent / "results"
INK, INK2, GRID, AXIS, ALONE, OURS = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#a9aea8", "#257de0"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "text.color": INK, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
                     "axes.edgecolor": AXIS, "axes.spines.top": False, "axes.spines.right": False, "svg.hashsalt": "pakka"})


def silent_errors(results: dict):
    """How many of the accepted values are wrong: Patram alone against the whole method."""
    sets = [s for s in results.values() if "ways" in s]
    fig, ax = plt.subplots(figsize=(8.6, 0.8 + 0.95 * len(sets)), dpi=200)
    for i, s in enumerate(sets):
        for j, (way, color) in enumerate((("Patram alone", ALONE), ("ALL CHECKS (this project)", OURS))):
            w, y = 100 * s["ways"][way]["error"], i + (j - 0.5) * 0.34
            ax.barh(y, w, height=0.3, color=color)
            ax.text(w + 0.12, y, f"{w:.1f}%", va="center", color=INK, fontweight="bold" if j else "normal")
    ax.set_yticks(range(len(sets)), [s["title"] for s in sets], color=INK)
    ax.invert_yaxis()
    ax.set_xlim(0, 1.08 * max(100 * s["ways"]["Patram alone"]["error"] for s in sets))
    ax.set_xticks([])
    ax.spines["bottom"].set_visible(False)
    ax.tick_params(length=0)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=c) for c in (ALONE, OURS)], labels=["Patram alone", "With the checks"], loc="center right", frameon=False, labelcolor=INK2)
    ax.set_title("Wrong values among those accepted", loc="left", fontsize=13, fontweight="bold", pad=12)
    fig.tight_layout()
    fig.savefig(OUT / "silent_errors.png")


def trade_off(results: dict):
    """Accuracy of the accepted values against how many are accepted, as the threshold on token probability moves."""
    shown = [results[g] for g in ("bills", "gst_public", "sroie", "cord") if g in results]
    fig, axes = plt.subplots(1, len(shown), figsize=(12.6, 3.7), dpi=200, sharey=True, squeeze=False)
    for ax, s in zip(axes[0], shown):
        for name, color in (("token probability only", ALONE), ("all checks", OURS)):
            pts = [(100 * p["coverage"], 100 * p["error"]) for _, p in s["curves"][name]]
            ax.plot(*zip(*pts), color=color, lw=2, solid_capstyle="round", solid_joinstyle="round")
        for way, color in (("Patram alone", ALONE), ("ALL CHECKS (this project)", OURS)):
            w = s["ways"][way]
            ax.plot(100 * w["coverage"], 100 * w["error"], "o", ms=9, color=color, mec="white", mew=2, clip_on=False, zorder=5)
        ax.set_title(s["title"], loc="left", fontsize=11, color=INK)
        ax.set_xlim(38, 101)
        ax.set_ylim(0, 10)
        ax.set_xticks([40, 60, 80, 100], ["40%", "60%", "80%", "100%"])
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(length=0)
        ax.spines["left"].set_visible(False)
        ax.set_xlabel("values accepted without a person")
    axes[0][0].set_yticks([0, 2, 4, 6, 8, 10], ["0%", "2%", "4%", "6%", "8%", "10%"])
    axes[0][0].set_ylabel("accepted values that are wrong")
    line = lambda c, **k: plt.Line2D([], [], color=c, lw=2, **k)
    dot = lambda c: plt.Line2D([], [], color=c, marker="o", ms=9, mec="white", mew=2, lw=0)
    fig.legend([line(ALONE), line(OURS), dot(ALONE), dot(OURS)], ["Patram's token probability only", "All checks", "Patram alone, no threshold", "The settings we chose"],
               loc="lower center", ncols=4, frameon=False, labelcolor=INK2, bbox_to_anchor=(0.5, -0.01))
    fig.suptitle("Lower and further right is better", x=0.012, ha="left", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(OUT / "trade_off.png")


if __name__ == "__main__":
    found = json.loads((OUT / "results.json").read_text())
    silent_errors(found)
    trade_off(found)
    print("wrote results/silent_errors.png and results/trade_off.png")

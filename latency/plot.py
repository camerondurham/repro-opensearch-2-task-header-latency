"""Render stock comparisons directly from the measured samples (Matplotlib 3.10.8)."""
import argparse
from pathlib import Path
from statistics import median

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

from report import read_results

INK, MUTED = "#203246", "#4B6379"
ON, OFF = "#B94913", "#11689D"
BANDS = ["before", "0", "500", "1000", "1500", "after"]
LABELS = ["Before", "0–25%", "25–50%", "50–75%", "75–100%", "After"]


def render(folder, dest):
    rows = read_results(folder)
    mpl.rcParams.update({"font.family": "DejaVu Sans", "text.color": INK,
                         "svg.fonttype": "none", "svg.hashsalt": "scroll-latency"})
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 6.05), width_ratios=[1.5, 1])
    fig.subplots_adjust(left=.058, right=.974, bottom=.252, top=.649, wspace=.14)
    fig.text(.035, .906, "Search latency during 2,000 update-by-query batches", size=20.5, weight="bold")
    fig.text(.036, .842, "Stock OpenSearch 2.19.0    /    Two nodes    /    80 searches per second on a separate index",
             size=12, color=MUTED)
    fig.legend([Patch(color=ON), Patch(color=OFF)], ["Tracking on", "Tracking off"],
               loc="upper right", bbox_to_anchor=(.987, .963), frameon=False,
               ncols=2, handlelength=1, columnspacing=1.2, fontsize=12)

    for panel, ax in enumerate(axes):
        ax.set_axisbelow(True)
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, colors=MUTED, pad=8, labelsize=10.5)
        ax.grid(axis="y", color="#D9E2E9", linewidth=.8)
        ax.set_xlabel("Update-by-query progress", color=MUTED, fontsize=11, labelpad=10)
        if not panel:
            key, scale, ticks = "p95_ms", 1, range(6)
            title = "Search p95 at the client (ms)"
            ax.axvspan(.50, 4.50, color="#F2F5F8", zorder=0)
        else:
            key, scale, ticks = "tx_B_per_update", 1e6, range(1, 5)
            title = "Coordinator sends (MB/update)"
        ax.text(0, 1.23, title, transform=ax.transAxes, weight="bold", size=13.5)
        ax.set_xticks(ticks, [LABELS[i] for i in ticks])
        ax.set_xlim(ticks[0]-.5, ticks[-1]+.5)
        late = []
        peak = 0
        for group, shift, color in [("on", -.195, ON), ("off", .195, OFF)]:
            for i in ticks:
                vals = [r[key]/scale for r in rows if r["run"].startswith(group) and r["band"] == BANDS[i]]
                count = len(vals)
                peak = max(peak, *vals)
                x = i + shift
                mid = median(vals)
                ax.bar(x, mid, color=color, width=.325, alpha=.25)
                ax.hlines(mid, x-.161, x+.161, color=color, linewidth=2.6)
                ax.scatter([x + .058*(j-(count-1)/2) for j in range(count)], vals, color=color, s=27,
                           edgecolors="white", linewidths=.7, clip_on=False, zorder=4)
                if i == 4:
                    late.append(mid)
        ax.set_ylim(0, peak * 1.10)
        caption = f"Last 500 updates     {late[0]:.3f} vs {late[1]:.3f} ms" if not panel else (
            f"Last 500 updates     {late[0]:.2f} MB vs {late[1]*1000:.2f} KB")
        ax.text(0, 1.085, caption, color=MUTED, transform=ax.transAxes, size=11.8)
    fig.text(.035, .103, f"Bars show the median of {count} runs per setting. Each dot is one run. "
             "Every 25% band covers 500 updates.", color=INK, size=11.4)
    fig.text(.035, .047, "The coordinator counters include all transport traffic. "
             "The same configured throttle produced different update rates.", color=MUTED, size=11)
    save(fig, dest)


def save(fig, dest):
    for ext in ("svg", "png"):
        fig.savefig(dest.with_suffix("." + ext), dpi=150, metadata={"Date": None})
    plt.close(fig)
    svg = dest.with_suffix(".svg")
    svg.write_text("".join(line.rstrip() + "\n" for line in svg.read_text().splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("destination", type=Path, help="Output stem for .png and .svg")
    args = parser.parse_args()
    render(args.folder, args.destination)

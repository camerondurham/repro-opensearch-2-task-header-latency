"""Plot the independent backports and both stock controls from raw measurements."""
import argparse
from pathlib import Path
from statistics import median

from backports import ARMS, read_runs
from plot import BANDS, INK, LABELS, MUTED, OFF, ON, mpl, plt, save

COLORS = [ON, OFF, "#078068", "#794BA8"]
NAMES = ["Stock on", "Stock off", "#23866", "#24005"]
MARKERS = ["o", "s", "D", "^"]


def style(ax):
    ax.set_axisbelow(True)
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, colors=MUTED, pad=8, labelsize=10.5)
    ax.tick_params(which="minor", length=0)


def series(rows, arm, key, band="1500"):
    return [r[key] for r in rows if r["run"] == arm and r["band"] == band]


def progress(rows, count, dest, version, repeat=None):
    paired = repeat is not None
    fig, axes = plt.subplots(1, 2, figsize=(14, 6.15), width_ratios=[1 if paired else 1.45, 1])
    fig.subplots_adjust(left=.061, right=.97, bottom=.235, top=.645, wspace=.13 if paired else .2)
    fig.text(.035, .909, f"Two independent scroll fixes on OpenSearch {version}", size=20, weight="bold")
    fig.text(.036, .845, "2,000 one-document batches    /    80 searches per second    /    "
             "Both backports keep tracking on", color=MUTED, size=12)
    for j, ax in enumerate(axes):
        style(ax)
        ax.grid(axis="y", color="#D9E2E9", linewidth=.8)
        traffic = j == 1 and not paired
        measurements = repeat if j and paired else rows
        key = "tx_B_per_update" if traffic else "p95_ms"
        ticks = range(1, 5) if traffic else range(6)
        ax.set_xticks(ticks, [LABELS[i] for i in ticks])
        ax.set_xlim(ticks[0]-.43, ticks[-1]+.43)
        ax.set_xlabel("Update-by-query progress", color=MUTED, fontsize=11, labelpad=10)
        if traffic:
            ax.set_title("Coordinator sends per update  ·  log scale", loc="left", size=13, weight="bold", pad=15)
            ax.set_yscale("log")
            ax.set_yticks([1e3, 3e3, 1e4, 3e4, 1e5, 3e5, 1e6, 3e6],
                          ["1 KB", "3 KB", "10 KB", "30 KB", "100 KB", "300 KB", "1 MB", "3 MB"])
            ax.set_ylim(900, 5e6)
        else:
            heading = ["First task", "Second task"][j] + "  ·  " if paired else ""
            ax.set_title(heading + "Search p95 at the client (ms)", loc="left", size=13, weight="bold", pad=15)
            ax.axvspan(.5, 4.5, color="#F2F5F8", zorder=0)
        for i, arm in enumerate(ARMS):
            values = [median(series(measurements, arm, key, BANDS[t])) for t in ticks]
            xs = [t + (i-1.5)*.086 for t in ticks]
            ax.plot(xs, values, label=NAMES[i], color=COLORS[i], linewidth=2.15, marker=MARKERS[i],
                    markersize=8, markeredgecolor="white", markeredgewidth=.8, linestyle="--" if i == 1 else "-")
        if not traffic:
            ax.set_ylim(0, ax.get_ylim()[1]*1.07)
    if paired:
        ymax = max(ax.get_ylim()[1] for ax in axes)
        for ax in axes:
            ax.set_ylim(0, ymax)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="center left", bbox_to_anchor=(.026, .784),
               ncols=4, frameon=False, fontsize=12, columnspacing=2)
    unit = "One fresh cluster per condition." if count == 1 else f"Each point is the median of {count} fresh clusters."
    fig.text(.036, .09, unit + " Each quarter covers 500 updates. Markers are offset within each window for clarity.",
             size=11.2)
    note = ("After a 700-update warm-up, each cluster ran both tasks on separate fresh indices." if paired else
            "Transport includes concurrent searches. The same throttle allowed different update rates.")
    fig.text(.036, .039, note, color=MUTED, size=11.2)
    save(fig, dest)


def spread(rows, count, dest, version):
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.65))
    fig.subplots_adjust(left=.111, right=.974, bottom=.266, top=.662, wspace=.26)
    fig.text(.035, .875, "Search latency in the last 500 updates and total task time", size=19.6, weight="bold")
    unit = "1 run" if count == 1 else f"{count} runs"
    fig.text(.036, .791, f"OpenSearch {version}    /    {unit} per condition    /    "
             "Both backports keep tracking on", color=MUTED, size=12)
    metrics = [("p95_ms", "Search p95 (ms)"), ("p99_ms", "Search p99 (ms)"), ("ubq_ms", "Task duration (s)")]
    for j, (ax, (key, title)) in enumerate(zip(axes, metrics)):
        style(ax)
        ax.set_title(title, loc="left", size=13.2, weight="bold", pad=13)
        ax.set_yticks(range(4), NAMES if j == 0 else [""]*4, size=11.5)
        ax.set_ylim(3.56, -.56)
        ax.grid(axis="x", color="#D9E2E9", linewidth=.8)
        for i, arm in enumerate(ARMS):
            values = [v/(1000 if j == 2 else 1) for v in series(rows, arm, key)]
            ys = [i + .49*(n-(count-1)/2)/max(1, count-1) for n in range(count)]
            ax.hlines(i, min(values), max(values), color=COLORS[i], alpha=.33, linewidth=1.6)
            ax.scatter(values, ys, color=COLORS[i], s=38, marker=MARKERS[i],
                       edgecolors="white", linewidths=.65, zorder=3)
            ax.vlines(median(values), i-.33, i+.33, color=INK, linewidth=2.1, zorder=4)
        ax.set_xlim(0, ax.get_xlim()[1]*1.02)
    order = " Within each row, rounds run from top to bottom." if count > 1 else ""
    fig.text(.036, .096, "Each marker represents one run. Dark ticks show medians." + order, size=11.2)
    save(fig, dest.with_name(dest.name + "-runs"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("destination", type=Path, help="Stem of the PNG and SVG filenames")
    parser.add_argument("--rounds", type=int, default=8)
    args = parser.parse_args()
    mpl.rcParams.update({"font.family": "DejaVu Sans", "text.color": INK,
                         "svg.fonttype": "none", "svg.hashsalt": "scroll-latency"})
    rows = read_runs(args.folder, args.rounds)
    if (args.folder / "branch.json").exists():
        repeat = read_runs(args.folder, args.rounds, repeat=True)
        progress(rows, args.rounds, args.destination, "2.19.9-SNAPSHOT", repeat)
    else:
        progress(rows, args.rounds, args.destination, "2.19.0")
        spread(rows, args.rounds, args.destination, "2.19.0")

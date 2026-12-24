"""Check the saved probe schedule and recompute progress-window metrics offline."""
import argparse
import csv
import gzip
import io
import json
from math import ceil
from pathlib import Path
from statistics import median

from local import BUILD, check

ORDER = ["on1", "off1", "off2", "on2", "switch", "clean1", "clean2"]
SERIES = {"full1": ORDER, "quick": ORDER[:2], "full2": ORDER}


def load(path):
    with gzip.open(path, "rt") as f:
        d = json.load(f)
    name = d["label"]
    check(name in ORDER and path.name == name + ".json.gz", "Unexpected run label")
    check(d["enabled"] == (not name.startswith("off")) and d["patched"] == name.startswith("clean"),
          "Unexpected treatment")
    validate_run(d, switch=name == "switch")
    return d


def validate_headers(count, enabled, patched):
    check(count > 0 if enabled and not patched else count == 0,
          f"Header control failed: {count} headers (tracking={enabled}, patched={patched})")


def validate_run(d, *, switch=False, build=BUILD):
    check(d["build"] == build and d["threads"] == 4 and d["qps"] == 80, "Unexpected fixture")
    validate_headers(d["headers"], d["enabled"], d["patched"])
    r = d["result"]
    check(r["updated"] == r["batches"] == r["total"] == 2000 and r["requests_per_second"] == 100
          and not any(r["retries"].values()) and not r["failures"] and not r["version_conflicts"]
          and not r["timed_out"], "Incomplete task")
    p = d["progress"]
    check(p[0][0] >= d["start"] and p[-1][2] == 2000, "Incomplete progress")
    check(all(a[0] <= a[1] < b[0] <= b[1] and all(a[i] <= b[i] for i in (2, 3, 4))
              for a, b in zip(p, p[1:])), "Invalid progress or reset counters")
    check(len(d["switches"]) == int(switch), "Switch mismatch")
    if d["switches"]:
        begin, end, count = d["switches"][0]
        anchor = next(i for i, row in enumerate(p) if row[2] >= 1000)
        check(p[anchor][2] == count and p[anchor][1] <= begin < end <= p[anchor+1][0], "Switch timing")
    check(all(0 <= start <= end and took >= 0 for _, start, end, took in d["probes"]), "Probe timing")


def summarize(d):
    p = d["progress"]
    probes = d["probes"]
    step = 1_000_000 // d["qps"]
    # Check all nominal slots through recovery. Workers can exit in any order after this.
    required = ceil((p[-1][1] + 2_900_000) / step)
    check(len(probes) >= required and all(probes[i][0] == i for i in range(required)), "Missing probe slots")

    def window(label, begin, end):
        # Assign by due time. Keep slow responses, even if they finish outside the window.
        samples = probes[ceil(begin/step):ceil(end/step)]
        check(len(samples) >= 100, f"Too few probes in {label}")
        wall = sorted(finish - start for _, start, finish, _ in samples)
        lag = sorted(start - slot * step for slot, start, _, _ in samples)
        server = sorted(took for _, _, _, took in samples)

        def pct(values, q):
            return values[ceil(len(values) * q / 100) - 1]

        return dict(run=d["label"], ubq_ms=d["result"]["took"], check_headers=d["headers"],
                    band=label, start_us=begin, end_us=end, searches=len(samples),
                    p50_ms=pct(wall, 50)/1000, p95_ms=pct(wall, 95)/1000, p99_ms=pct(wall, 99)/1000,
                    lag99_ms=pct(lag, 99)/1000, server95_ms=pct(server, 95))

    yield window("before", 0, d["start"])
    for lo in range(0, 2000, 500):
        rows = [row for row in p if lo <= row[2] < lo + 500]
        if d["switches"] and lo >= 1000:
            rows = [row for row in rows if row[0] >= d["switches"][0][1]]
        check(len(rows) > 1, f"Insufficient polls at {lo}")
        a, b = rows[0], rows[-1]
        row = window(str(lo), a[1], b[0])
        n = b[2] - a[2]
        check(n > 0, "No updates")
        yield dict(row, first_updated=a[2], last_updated=b[2],
                   updates_s=round(n * 1e6/(b[1]-a[1]), 2),
                   tx_B_per_update=round((b[3]-a[3])/n), rx_B_per_update=round((b[4]-a[4])/n))
    yield window("after", p[-1][1], p[-1][1] + 2_900_000)


def table(folder, expected=None):
    available = [name for name in ORDER if (folder / (name + ".json.gz")).is_file()]
    check(available in (ORDER[:2], ORDER), "Expected an on/off pair or the complete full run")
    check(expected is None or available == expected, "Incomplete recorded sequence")
    print("Headers are counted on a separate 24-document check. Search latencies are in ms.")
    print("Run     headers  UBQ(s)   p95 by 500 updates                 late p99   late tx B/update")
    records = []
    for name in available:
        path = folder / (name + ".json.gz")
        d = load(path)
        rows = list(summarize(d))
        records += rows
        values = " ".join(f"{r['p95_ms']:7.3f}" for r in rows[1:5])
        late = rows[4]
        print(f"{name:7} {d['headers']:7}  {d['result']['took']/1000:6.2f}   {values} "
              f"{late['p99_ms']:12.3f} {late['tx_B_per_update']:18,}")
    return records


def read_results(folder):
    if (folder / "on1.json.gz").exists():
        return table(folder)
    records = []
    for name, order in SERIES.items():
        print(name)
        records.extend(dict(series=name, **row) for row in table(folder / name, order))
    print("Medians across runs, excluding warm-up")
    print("Group    Count   early p95   late p95   late p99   late tx B/update    UBQ ms")
    for prefix in ("on", "off", "switch", "clean"):
        group = [r for r in records if r["run"].startswith(prefix)]
        early = [r["p95_ms"] for r in group if r["band"] == "0"]
        late = [r for r in group if r["band"] == "1500"]
        p95, p99, tx, ms = (median(r[k] for r in late) for k in
                            ("p95_ms", "p99_ms", "tx_B_per_update", "ubq_ms"))
        print(f"{prefix:8} {len(late):5} {median(early):11.3f} {p95:10.3f} {p99:10.3f} {tx:18,.0f} {ms:9.0f}")
    return records


def to_csv(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=rows[1].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--write", action="store_true", help="Save summary.csv for this run")
    parser.add_argument("--verify", action="store_true", help="Compare against saved summary.csv")
    args = parser.parse_args()
    check(not (args.write and args.verify), "Choose one of --write and --verify")
    text = to_csv(read_results(args.folder))
    summary = args.folder / "summary.csv"
    if args.write:
        summary.write_text(text)
    if args.verify:
        check(summary.read_text() == text, "Computed results differ from saved summary")
        print("Matched summary.csv")

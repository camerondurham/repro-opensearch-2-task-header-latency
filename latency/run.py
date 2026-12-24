"""Run a stock tracking crossover on disposable OpenSearch 2.19.0 nodes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
import json
from pathlib import Path
import tempfile
import time

from local import ARCHIVE, BUILD, SHA, URL, check, cluster, connection, download, request, unpack, verify
from report import table, to_csv, validate_headers

DOCS = 2000
QPS = 80
THREADS = 4
RATE = 100
SETTING = "task_resource_tracking.enabled"
SEARCH = {"size": 0, "query": {"term": {"val": 5}}}


def tracking(client, ports, enabled):
    response = request(client, "/_cluster/settings", {"transient": {SETTING: enabled}}, "PUT")
    check(response["acknowledged"], "Setting update failed")
    for port in ports:
        with closing(connection(port)) as node:
            settings = request(node, "/_cluster/settings?local=true&flat_settings=true")
            check(settings["transient"][SETTING] == str(enabled).lower(), "Node setting mismatch")


def seed(c, index, docs, shards=2):
    settings = {"number_of_shards": shards, "number_of_replicas": 0,
                "refresh_interval": "-1", "index.translog.durability": "async"}
    mapping = {"properties": {"val": {"type": "integer"}}}
    request(c, "/" + index, {"settings": settings, "mappings": mapping}, "PUT")
    bulk = "".join('{"index":{"_id":"%d"}}\n{"val":%d}\n' % (i, i % 7) for i in range(docs))
    r = request(c, f"/{index}/_bulk?refresh=true&filter_path=errors", bulk)
    check(not r["errors"] and request(c, f"/{index}/_count")["count"] == docs, "Seed failed")


def validate(r, docs):
    check(r["total"] == r["updated"] == r["batches"] == docs and not r["timed_out"]
          and not r["failures"] and not r["version_conflicts"] and not any(r["retries"].values()),
          f"Unexpected UBQ result: {str(r)[:500]}")


def search(c):
    r = request(c, "/reads/_search?request_cache=false", SEARCH)
    check(not r["timed_out"] and r["_shards"]["successful"] == 6
          and not r["_shards"]["failed"] and r["hits"]["total"]["value"] == 292, "Bad probe")
    return r["took"]


def txrx(c):
    stats = request(c, "/_nodes/_local/stats/transport")
    t = next(iter(stats["nodes"].values()))["transport"]
    return t["tx_size_in_bytes"], t["rx_size_in_bytes"]


def measure(ports, label, enabled, switch=False, warm=False, *, build=BUILD, patched=False):
    """All times are relative microseconds. Each worker keeps one HTTP connection."""
    print(f"{label}  tracking={enabled}  switch={switch}", flush=True)
    with closing(connection(ports[0])) as c, ThreadPoolExecutor(THREADS) as pool:
        tracking(c, ports, enabled)
        n = 700 if warm else DOCS
        seed(c, label, n)
        # A small separate synchronous UBQ counts headers without hitting HTTP client limits.
        seed(c, label + "-check", 24)
        headers = []
        r = request(c, f"/{label}-check/_update_by_query?scroll_size=1", {}, headers=headers)
        validate(r, 24)
        if not warm:
            validate_headers(len(headers), enabled, patched)
        origin = time.monotonic_ns()

        def clock():
            return (time.monotonic_ns() - origin) // 1000

        samples = []
        running = True

        def worker(offset):
            with closing(connection(ports[0])) as client:
                slot = offset
                while running:
                    due = slot * 1_000_000 // QPS
                    time.sleep(max(0, due - clock()) / 1e6)
                    start = clock()
                    took = search(client)
                    samples.append([slot, start, clock(), took])
                    slot += THREADS

        jobs = [pool.submit(worker, i) for i in range(THREADS)]

        def check_probes():
            # A failed worker invalidates the run. Don't wait for the full UBQ
            # (or its five-minute deadline) before noticing its exception.
            for job in jobs:
                if job.done():
                    job.result()

        progress, switches = [], []
        try:
            time.sleep(3)
            check_probes()
            start = clock()
            rate = -1 if warm else RATE
            path = f"/{label}/_update_by_query?scroll_size=1&slices=1&wait_for_completion=false&requests_per_second={rate}"
            task = request(c, path, {"query": {"match_all": {}}})["task"]
            while True:
                check_probes()
                check(clock() - start < 300_000_000, "Task exceeded five minutes")
                before = clock()
                resp = request(c, "/_tasks/" + task)
                check("error" not in resp, str(resp.get("error")))
                updated = resp["task"]["status"]["updated"]
                tx, rx = txrx(c)
                progress.append([before, clock(), updated, tx, rx])
                if resp["completed"]:
                    break
                if switch and not switches and updated >= n // 2:
                    start_change = clock()
                    tracking(c, ports, False)
                    switches.append([start_change, clock(), updated])
                time.sleep(0.25)
            result = resp["response"]
            validate(result, n)
            check(bool(switches) == switch, "Switch did not run")
            check_probes()
            time.sleep(3)
        finally:
            running = False
            for job in jobs:
                job.result()
        print(f"  {len(headers)} check headers, {n} updates in {result['took']/1000:.2f}s, "
              f"{len(samples)} searches", flush=True)
        return dict(label=label, build=build, enabled=enabled, patched=patched, qps=QPS, threads=THREADS,
                    headers=len(headers), result=result, start=start, switches=switches,
                    progress=progress, probes=sorted(samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use an existing verified OpenSearch min tarball")
    parser.add_argument("--full", action="store_true", help="ABBA, mid-task disable, then two patched runs")
    parser.add_argument("--out", type=Path, help="New directory for numeric measurements")
    args = parser.parse_args()
    if args.out:
        args.out.mkdir(parents=True)
        out = args.out
    else:
        results = Path(__file__).resolve().parents[1] / "results"
        results.mkdir(exist_ok=True)
        out = Path(tempfile.mkdtemp(prefix="run-", dir=results))
    print(f"Measurements in {out}", flush=True)
    with tempfile.TemporaryDirectory(dir=out) as scratch:
        archive = args.archive or Path(scratch) / ARCHIVE
        if not args.archive:
            download(URL, archive)
        verify(archive, SHA)
        dist = unpack(archive, Path(scratch))
        stock = [("on1", True), ("off1", False)]
        if args.full:
            stock += [("off2", False), ("on2", True), ("switch", True)]
        runs = [(False, stock)]
        if args.full:
            runs.append((True, [("clean1", True), ("clean2", True)]))
        for patched, arms in runs:
            with cluster(dist, patched, scratch) as ports:
                with closing(connection(ports[0])) as c:
                    seed(c, "reads", 2048, 6)
                measure(ports, "warm", True, warm=True)
                for label, enabled in arms:
                    r = measure(ports, label, enabled, switch=label == "switch", patched=patched)
                    with gzip.open(out / (label + ".json.gz"), "wt") as f:
                        json.dump(r, f, separators=(",", ":"))
    (out / "summary.csv").write_text(to_csv(table(out)))
    print(f"Saved {out / 'summary.csv'}")


if __name__ == "__main__":
    main()

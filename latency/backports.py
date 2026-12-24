"""Compare two independent 2.19 backports with fresh stock tracking-on and -off controls."""
import argparse
from contextlib import closing
import csv
import gzip
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import tempfile
from zipfile import ZipFile

from local import ARCHIVE, BUILD, SHA, URL, check, cluster, connection, download, request, sha256, unpack, verify
from report import summarize, to_csv, validate_run
from run import measure, seed, tracking, validate

ROOT = Path(__file__).resolve().parents[1]
BRANCH = "6cd6301be2b2ba03ee274204b2334871f4a77a3e"
SOURCES = {
    "23866": {
        "action/search/TransportSearchScrollAction.java":
            "336395d8a11e8368cf6a746fae93281e8fd698ee76749552076145fad679b523",
    },
    "24005": {
        "action/search/SearchTransportService.java":
            "981b7f84365c4d987d2731226560a4b09c462aedabe700cefbbb872b66d1f8a6",
        "search/SearchService.java":
            "4ef630218cd27e362a7031ff94ab4970b69b33ae3dee861a8491f8ac22377258",
    },
}
PATCHES = {
    "23866": "f7dec4c01df982ef2ebd2eb49f5e235ea6aac9328d5e88d3b2f79ada1e304df8",
    "24005": "050f8e80d4811d5d7414595b6a45782f7a6524c3bbff08e7e36e94b9ad885522",
}
JARS = {
    "stock": "fb05259b5f9af46111925f49392f4d902af0fa10d6514d7a262bd33783ce9f64",
    "23866": "7f160724037465554565bec5492f22cddd0f859eb9ff01a3ad9d99d9f2633eef",
    "24005": "5ba55175d2f4d465c4f5ed0ffb4b02bccc5bd27eb95a8433ee8263a42fc7a6eb",
}
# In each four-round cycle every treatment occupies every position once.
ARMS = ("on", "off", "23866", "24005")
ORDERS = [(0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1)]


def build(pr, base, dist):
    """Start from the release for each PR. Prove we can reproduce the classes before editing."""
    patch = ROOT / "backports" / f"{pr}.patch"
    verify(patch, PATCHES[pr])
    root = base / pr
    jdk = dist / "jdk/bin"
    stock = dist / "lib/opensearch-2.19.0.jar"
    verify(stock, JARS["stock"])
    sources = []
    for name, sha in SOURCES[pr].items():
        rel = f"server/src/main/java/org/opensearch/{name}"
        src = root / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        download(f"https://raw.githubusercontent.com/opensearch-project/OpenSearch/{BUILD}/{rel}", src)
        verify(src, sha)
        sources.append(src)

    def compile_into(out):
        subprocess.run([jdk / "javac", "-proc:none", "--release", "11", "-g", "-cp", dist / "lib/*",
                        "-d", out, *sources], check=True)
        return {f.relative_to(out).as_posix(): f.read_bytes() for f in out.rglob("*.class")}

    original = compile_into(root / "original")
    with ZipFile(stock) as z:
        check(original and all(z.read(name) == data for name, data in original.items()),
              "Unmodified compilation differs from the release")
    subprocess.run(["patch", "--batch", "--fuzz=0", "-s", "-p1", "-i", patch], cwd=root, check=True)
    classes = root / "classes"
    modified = compile_into(classes)
    check(modified.keys() == original.keys(), "Unexpected class set")
    changed = sorted(k for k in modified if modified[k] != original[k])
    check_classes(pr, changed)
    jar = root / stock.name
    shutil.copyfile(stock, jar)
    subprocess.run([jdk / "jar", "--update", "--file", jar, "--date=1980-01-01T00:00:02Z", *changed],
                   env=dict(os.environ, TZ="UTC"), cwd=classes, check=True)
    verify(jar, JARS[pr])
    return jar


def role_matrix():
    yield True, "stock", "stock"
    yield False, "stock", "stock"
    for pr in PATCHES:
        yield True, pr, pr
        yield True, pr, "stock"
        yield True, "stock", pr


def roles(dist, base, servers):
    """Isolate the node responsible for stopping accumulation. No latency claims here."""
    rows = []
    for enabled, coord, data in role_matrix():
        nodes = {"coord": servers[coord], "data": servers[data]}
        with cluster(dist, False, base, servers=nodes) as ports, closing(connection(ports[0])) as c:
            tracking(c, ports, enabled)
            for shards in (1, 2):
                index = f"check-{shards}"
                seed(c, index, 24, shards)
                headers = []
                result = request(c, f"/{index}/_update_by_query?scroll_size=1", {}, headers=headers)
                validate(result, 24)
                row = dict(enabled=enabled, coordinator=coord, data=data, shards=shards,
                           updated=result["updated"], batches=result["batches"], headers=len(headers))
                print(row, flush=True)
                rows.append(row)
    return rows


def verify_roles(folder):
    with (folder / "roles.csv").open() as f:
        rows = list(csv.DictReader(f))
    cases = [(on, c, d, n) for on, c, d in role_matrix() for n in (1, 2)]
    for row, (enabled, coord, data, shards) in zip(rows, cases, strict=True):
        check((row["enabled"], row["coordinator"], row["data"], int(row["shards"]))
              == (str(enabled), coord, data, shards), "Unexpected node placement")
        check(row["updated"] == row["batches"] == "24", "Incomplete role check")
        expect_usage = enabled and coord != "23866" and data != "24005"
        check(int(row["headers"]) > 0 if expect_usage else int(row["headers"]) == 0,
              f"Unexpected header count for {row}")


def builds(dist, base):
    servers = {"stock": (None, JARS["stock"])}
    for pr in PATCHES:
        servers[pr] = (build(pr, base, dist), JARS[pr])
    return servers


def check_classes(pr, changed):
    expected = {"org/opensearch/" + s.removesuffix(".java") for s in SOURCES[pr]}
    actual = {k.removesuffix(".class").split("$", 1)[0] for k in changed}
    check(actual == expected and all(k + ".class" in changed for k in expected),
          f"Unexpected changed classes for #{pr}")


def branch_servers(out, dist, archive, coordinator, producer):
    """Use locally built 2.19 JARs. Their manifests contain build-specific metadata."""
    name = "opensearch-2.19.9-SNAPSHOT"
    check(dist.name == name, "Unexpected branch distribution")
    stock = dist / "lib" / (name + ".jar")
    servers = {"stock": (None, sha256(stock))}
    changed = {}
    with ZipFile(stock) as original:
        classes = {k for k in original.namelist() if k.endswith(".class")}
        for pr, jar in (("23866", coordinator), ("24005", producer)):
            with ZipFile(jar) as patch:
                check(classes == {k for k in patch.namelist() if k.endswith(".class")}, "Class set changed")
                changed[pr] = sorted(k for k in classes if patch.read(k) != original.read(k))
                check_classes(pr, changed[pr])
            servers[pr] = (jar, sha256(jar))
    receipt = dict(build=BRANCH, archive_sha256=sha256(archive),
                   class_count=len(classes), changed_classes=changed,
                   servers={k: digest for k, (_, digest) in servers.items()})
    (out / "branch.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return servers


def schedule(rounds, jars):
    for i in range(rounds):
        for pos, idx in enumerate(ORDERS[i % len(ORDERS)], 1):
            arm = ARMS[idx]
            variant = arm if arm in PATCHES else "stock"
            yield dict(round=i+1, position=pos, label=arm, enabled=arm != "off", patched=arm in PATCHES,
                       server_sha256=jars[variant])


def record(dist, base, servers, out, rounds, *, build=BUILD, java_home=None):
    jars = {k: digest for k, (_, digest) in servers.items()}
    # A second task on the branch checks sensitivity to JVM warm-up. Keep it separate.
    tasks = ["job", "repeat"] if build == BRANCH else ["job"]
    for plan in schedule(rounds, jars):
        arm = plan["label"]
        print(f"Round {plan['round']}/{rounds}   position {plan['position']}   {arm}", flush=True)
        server = servers[arm if arm in PATCHES else "stock"]
        with cluster(dist, False, base, servers={"coord": server, "data": server},
                     build=build, java_home=java_home) as ports:
            with closing(connection(ports[0])) as client:
                seed(client, "reads", 2048, 6)
            measure(ports, "warm", True, warm=True, build=build)
            for index in tasks:
                run = measure(ports, index, plan["enabled"], build=build)
                # Use the same index name in every cluster. Only the report labels differ.
                run.update(round=plan["round"], position=plan["position"], label=arm,
                           patched=server[0] is not None, server_sha256=server[1])
                if build == BRANCH:
                    run["index"] = index
                filename = "runs.jsonl.gz" if index == "job" else "repeat.jsonl.gz"
                with gzip.open(out / filename, "at") as f:
                    f.write(json.dumps(run, separators=(",", ":")) + "\n")
                validate_run(run, build=build)
                late = list(summarize(run))[4]
                print(f"  late p95 {late['p95_ms']} ms, {late['tx_B_per_update']:,} B/update", flush=True)


def read_runs(folder, rounds, *, repeat=False):
    for pr, digest in PATCHES.items():
        verify(ROOT / "backports" / f"{pr}.patch", digest)
    build, jars = BUILD, JARS
    if (folder / "branch.json").exists():
        receipt = json.loads((folder / "branch.json").read_text())
        build, jars = receipt["build"], receipt["servers"]
        check(build == BRANCH and jars.keys() == JARS.keys() and len(set(jars.values())) == 3,
              "Invalid branch builds")
        for pr in PATCHES:
            check_classes(pr, receipt["changed_classes"][pr])
    rows = []
    with gzip.open(folder / ("repeat.jsonl.gz" if repeat else "runs.jsonl.gz"), "rt") as f:
        for plan in schedule(rounds, jars):
            line = f.readline()
            check(line, f"Missing run {plan}")
            d = json.loads(line)
            if build == BRANCH:
                check(d["index"] == ("repeat" if repeat else "job"), "Incorrect task within cluster")
            check(all(d[k] == v for k, v in plan.items()), f"Unexpected treatment or order at {plan}")
            validate_run(d, build=build)
            rows.extend(dict(round=d["round"], position=d["position"], **row) for row in summarize(d))
        check(not f.read(), "Unexpected additional runs. Check --rounds.")
    return rows


def describe(rows):
    print("Medians of individual runs, early = first 500 updates, late = last 500")
    print("Run    n    early p95   late p95   late p99   late tx B/update   late rx B/update   UBQ ms")
    by_round = {}
    for arm in ARMS:
        runs = [r for r in rows if r["run"] == arm]
        early = median(r["p95_ms"] for r in runs if r["band"] == "0")
        late = [r for r in runs if r["band"] == "1500"]
        by_round[arm] = {r["round"]: r["p95_ms"] for r in late}
        p95, p99, tx, rx, ms = (median(r[k] for r in late) for k in
                               ("p95_ms", "p99_ms", "tx_B_per_update", "rx_B_per_update", "ubq_ms"))
        print(f"{arm:6} {len(late):2} {early:11.3f} {p95:10.3f} {p99:10.3f} {tx:18,.0f} {rx:18,.0f} {ms:8.0f}")
    print("Late p95 differences within each round (ms)")
    for arm in ARMS[1:]:
        for ref in ("on", "off"):
            if arm != ref:
                diffs = [v - by_round[ref][i] for i, v in by_round[arm].items()]
                print(f"{arm} vs {ref}: median {median(diffs):+.3f}, lower in "
                      f"{sum(d < 0 for d in diffs)}/{len(diffs)} rounds")


def summaries(folder, rounds, *, verify_only=False):
    files = ["summary.csv"]
    if (folder / "branch.json").exists():
        files.append("repeat.csv")
    for filename in files:
        print(filename)
        rows = read_runs(folder, rounds, repeat=filename == "repeat.csv")
        if verify_only:
            check(to_csv(rows) == (folder / filename).read_text(), "Computed summary differs")
        else:
            (folder / filename).write_text(to_csv(rows))
        describe(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rounds", type=int, default=1, help="Four fresh clusters per round")
    mode.add_argument("--roles-only", action="store_true",
                      help="Run or verify only the 2.19.0 placement checks, without latency measurements")
    parser.add_argument("--archive", type=Path, help="Reuse a local OpenSearch 2.19.0 min tarball")
    parser.add_argument("--out", type=Path, help="New directory for this experiment")
    parser.add_argument("--roles", action="store_true", help="Also check node placement with short tasks")
    parser.add_argument("--branch-builds", type=Path, nargs=3, metavar=("STOCK_TAR", "JAR_23866", "JAR_24005"),
                        help="Run twice per cluster on three trusted local builds of the pinned 2.19 branch")
    parser.add_argument("--verify", type=Path, help="Offline check of existing measurements instead of running")
    args = parser.parse_args()
    if args.roles_only and (args.roles or args.branch_builds):
        parser.error("--roles-only cannot be combined with --roles or --branch-builds")
    check(args.rounds >= 1, "Expected at least one round")
    check(not args.branch_builds or not (args.roles or args.verify), "Branch builds are for timed runs only")
    if args.verify:
        check(not (args.out or args.archive), "Cannot use --verify with --out or --archive")
        if not args.roles_only:
            summaries(args.verify, args.rounds, verify_only=True)
        if args.roles or args.roles_only:
            verify_roles(args.verify)
        return
    if args.out:
        out = args.out.resolve()
        out.mkdir(parents=True)
    else:
        out = Path(tempfile.mkdtemp(prefix="run-", dir=ROOT / "results"))
    print(f"Measurements in {out}", flush=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        base = Path(tmp)
        archive = args.archive.resolve() if args.archive else base / ARCHIVE
        if not args.archive:
            download(URL, archive)
        verify(archive, SHA)
        if args.branch_builds:
            # Keep the exact same JDK for the no-JDK snapshot distribution.
            subprocess.run(["tar", "-xzf", archive, "-C", base, "opensearch-2.19.0/jdk"], check=True)
            stock, coordinator, producer = [p.resolve() for p in args.branch_builds]
            dist = unpack(stock, base)
            servers = branch_servers(out, dist, stock, coordinator, producer)
            record(dist, base, servers, out, args.rounds, build=BRANCH, java_home=base / "opensearch-2.19.0/jdk")
        else:
            dist = unpack(archive, base)
            servers = builds(dist, base)
            if not args.roles_only:
                record(dist, base, servers, out, args.rounds)
        if not args.roles_only:
            summaries(out, args.rounds)
        if args.roles or args.roles_only:
            (out / "roles.csv").write_text(to_csv(roles(dist, base, servers)))
            verify_roles(out)


if __name__ == "__main__":
    main()

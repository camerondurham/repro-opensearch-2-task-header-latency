# Can task tracking stay on during a long scroll?

**Both patches independently removed the progressive traffic growth and reduced late search latency.** We tested two manual 2.19.0 backports with `task_resource_tracking.enabled=true` and repeated the same workload on unmodified nodes with tracking on and off. Each treatment ran in a fresh cluster in each of eight rounds. The patches were never combined.

Run `python3 latency/backports.py` from the repo root for one four-way comparison. [Full instructions](#how-to-reproduce) · [Coordinator patch](23866.patch) · [Data-node patch](24005.patch) · [2.19 maintenance branch](branch.md)

![Concurrent search p95 and outbound transport during update-by-query. Both backports avoid the late increase seen on stock with tracking on.](../figures/backports.png)

## Results on the 2.19.0 release

Each cell is a median of eight run-level measurements. Early and late cover the first and last 500 of 2,000 updates. Search times are measured at the client in milliseconds. Traffic uses decimal KB and MB.

| Build | Tracking | Early p95 | Late p95 | Late p99 | Late bytes sent per update | Task time |
|---|---|---:|---:|---:|---:|---:|
| Stock | On | 10.64 | 18.13 | 30.86 | 2.83 MB | 57.7 s |
| Stock | Off | 8.08 | 6.41 | 18.70 | 2.39 KB | 25.9 s |
| [#23866](https://github.com/opensearch-project/OpenSearch/pull/23866) | On | 13.18 | 6.69 | 16.36 | 2.89 KB | 26.4 s |
| [#24005](https://github.com/opensearch-project/OpenSearch/pull/24005) | On | 11.33 | 7.61 | 21.64 | 2.69 KB | 26.3 s |

- **Each patch beat stock on in 8/8 rounds for late p95.** Subtracting the same round's stock-on p95 gave median reductions of 10.74 ms for #23866 and 11.09 ms for #24005. Against stock off, the corresponding median differences were +0.04 and +0.80 ms. Paired differences can differ from subtracting the column medians.
- **Neither patch consistently won head to head.** #23866 had lower late p95 in six rounds. Its paired advantage ranged from 6.31 ms faster to 3.86 ms slower. The patches split task-time wins four apiece. The choice depends on [which nodes will run the fix](#which-node-needs-the-fix).
- **Progress mattered.** Late p95 exceeded early p95 in 7/8 stock-on runs, 0/8 stock-off runs, 0/8 with #23866 and 1/8 with #24005. Median stock-on p95 fell to 5.20 ms after completion. All 32 tasks finished 2,000 updates without retries, failures or conflicts. Of 103,602 recorded searches, 100,354 fell inside the six measurement windows per run.

![Every run's late search p95, late p99 and full task duration, including outliers](../figures/backports-runs.png)

**The clearest signal was transport.** With tracking on, stock sent 0.397, 1.212, 2.020 and 2.830 MB per update across the four quarters. Neither patch exceeded 3.3 KB per update in any final quarter. The 24-document check returned 47 resource headers in each stock-on run and zero in the other 24 runs. The counters include all coordinator traffic, including unrelated searches. At the same configured throttle, the median late update rate was 25.1/s on stock with tracking on, 80.4/s with it off, 77.4/s with #23866 and 76.9/s with #24005.

**Latency still varied.** In round 4, stock off already had an 85.13 ms p95 before the task, with 189.73 ms p99 client scheduling delay. Both patches sometimes started high too. Their 700-update warm-ups took less time. Late p99 exceeded the same round's stock-on value once with #23866 and twice with #24005. All runs are retained. These single-host measurements support the scroll mechanism in this workload. They cannot predict a production speedup or establish that either fix is equivalent to turning off tracking.

The [maintenance-branch experiment](branch.md) repeats the comparison with Gradle builds of 2.19.9-SNAPSHOT and a second task on each cluster to check the effect of warm-up. Its results are reported separately.

## Which node needs the fix?

The [short placement test](../results/backports/roles.csv) counted literal `TASK_RESOURCE_USAGE` lines on the HTTP response of a separate 24-document update-by-query. With one shard the scroll uses query+fetch. Two shards exercise separate query and fetch actions. All 16 tasks completed all 24 updates.

| Tracking | Coordinator | Data node | Headers, 1 shard | Headers, 2 shards |
|---|---|---|---:|---:|
| On | Stock | Stock | 24 | 47 |
| Off | Stock | Stock | 0 | 0 |
| On | #23866 | #23866 | 0 | 0 |
| On | **#23866** | Stock | 0 | 0 |
| On | Stock | #23866 | 24 | 47 |
| On | #24005 | #24005 | 0 | 0 |
| On | #24005 | Stock | 24 | 47 |
| On | Stock | **#24005** | 0 | 0 |

**#23866 protects the coordinating path**, including when the data node still emits headers. **#24005 suppresses unused headers at the source** and needs coverage on the data nodes handling scrolls. In practice, a node can fill either role depending on where the request lands. These checks isolate header propagation with a single data node. They do not measure mixed-node latency, rolling restarts or cross-cluster search.

## Regression checks

[Gradle test counts](../results/backports/tests.csv) come from the test XML. On unmodified 2.19.0 all three new tests failed at the intended assertions. The scroll callback still had usage headers, the simulated failure listener saw the injected values, and 14 query/scroll responses carried usage in the transport test.

- With #23866, all seven selected tests passed. The multi-page test saw no usage at completion. On an invalid scroll ID the failure listener kept the unrelated header.
- With #24005, all 44 selected tests passed. The transport test observed all three scroll actions without resource headers and saw resource usage on ordinary query and fetch responses.

These are targeted checks. They do not establish compatibility with every plugin or cancellation path. The offline workflow verifies the retained measurements. The live benchmark and OpenSearch source tests run separately.

## How to reproduce

On Linux x86-64, run as a non-root user with Python 3.10+, curl, tar and GNU patch. Allow about 3 GiB of free disk and enough memory for two 512 MiB heaps plus native allocations. The runner downloads the [2.19.0 minimal distribution](https://artifacts.opensearch.org/releases/core/opensearch/2.19.0/opensearch-min-2.19.0-linux-x64.tar.gz) and three pinned Java files. Use `--archive PATH` to reuse a tarball. All nodes are disposable and listen on loopback.

If you only need to check which node must run each patch, skip the timed rounds:

```sh
python3 latency/backports.py --roles-only
python3 latency/backports.py --roles-only --verify results/backports  # saved CSV only, offline
```

The live command still builds both patches and starts eight fresh two-node clusters for the 16 short checks. It writes and validates only `roles.csv`. There are no timed warm-ups, probes or latency claims. Use the printed run directory instead of `results/backports` to check your own CSV.

For search latency, choose a short comparison or the full experiment from the repo root.

```sh
python3 latency/backports.py                    # one round, four fresh clusters
python3 latency/backports.py --rounds 8 --roles # 32 timed tasks plus the placement checks
```

The runner writes to a new `results/run-*/` directory. To verify the saved runs offline and optionally rebuild the graphs with Matplotlib 3.10.8, use the following commands.

```sh
(cd results/backports && sha256sum -c SHA256SUMS)
python3 latency/backports.py --rounds 8 --roles --verify results/backports
python3 latency/plot_backports.py results/backports figures/backports
```

### What is held constant

- Every run gets a new coordinating-only node, a data node and the same [probe, warm-up, update-by-query and poller](../latency/run.py) as the [tracking comparison](../latency/). Both nodes run the same build in a timed run. The machine has a four-CPU quota and 16 GiB memory limit. Each JVM uses two processors and a 512 MiB heap.
- Every cluster first completes a discarded 700-update warm-up with tracking enabled. Next the runner applies the requested setting and checks it locally on **both** nodes. A synchronous 24-document check counts response headers. A new asynchronous task updates 2,000 documents on two shards with one document per batch, one slice and a throttle of 100 requests/s.
- Four connections schedule 80 searches/s through the coordinator against a separate, unchanged six-shard index. Every search must return 292 matches. The same [window calculation](../latency/README.md#evidence-and-calculation) takes a nearest-rank percentile per run, then a median across runs. The first and last 500 updates define early and late. A slower run cannot outweigh a faster one by producing more probes.
- Each four-round cycle runs the orders below. Every treatment appears in each position once, and every ordered pair of adjacent treatments occurs once within the cycle's four rounds. The saved experiment repeats the cycle twice.

| Rounds | First | Second | Third | Fourth |
|---|---|---|---|---|
| 1, 5 | Stock on | Stock off | #24005 | #23866 |
| 2, 6 | Stock off | #23866 | Stock on | #24005 |
| 3, 7 | #23866 | #24005 | Stock off | Stock on |
| 4, 8 | #24005 | Stock on | #23866 | Stock off |

### What each patch changes

Both are independent, manual ports to [OpenSearch 2.19.0](https://github.com/opensearch-project/OpenSearch/tree/fd9a9d90df25bea1af2c6a85039692e815b894f5). The upstream PRs target `main`.

- [23866.patch](23866.patch) adapts [#23866](https://github.com/opensearch-project/OpenSearch/pull/23866) at [55c5fb7](https://github.com/opensearch-project/OpenSearch/commit/55c5fb7ee5422c1c73b4460d1895a60baa726f94). The coordinator removes only `TASK_RESOURCE_USAGE` before invoking the success or failure listener. This branch has no separate `executeScroll` method. The port wraps `doExecute` and obtains its thread pool from the existing transport service.
- [24005.patch](24005.patch) adapts [#24005](https://github.com/opensearch-project/OpenSearch/pull/24005) at [cabf6b0](https://github.com/opensearch-project/OpenSearch/commit/cabf6b0815ed0085b371ebdf88f4df65d0832515). Data nodes skip the writes for query/scroll and query+fetch/scroll. The fetch/id/scroll handler uses a separate entry point to the shared 2.19 fetch implementation. Normal fetches still write usage.
- The [runner](../latency/backports.py) starts twice from the pristine server JAR. It checks the download and patch hashes, then uses the bundled JDK 21.0.6 with `javac --release 11 -g -proc:none`. Every unmodified class it compiles must match its release bytes. It then applies **one** patch, recompiles, updates only changed class files and verifies the resulting JAR on each node before startup. All builds report the same base version over HTTP, so the measurements also retain the JAR SHA-256. The [earlier local cleanup](../proposed-fix.patch) plays no part in these runs.

### Check the source backports

Use a separate clean OpenSearch checkout per patch. Run the corresponding block from that checkout with `REPRO` set to the absolute path to this repository. These tests use the OpenSearch source build. The timed experiment above uses the minimal release and changes only the specified classes.

```sh
git apply "$REPRO/backports/23866.patch"
./gradlew -Dtests.seed=726A3EAE347685F8 -Dtests.jvms=1 \
  :server:test --tests 'org.opensearch.action.search.TransportSearchScrollActionTests' \
               --tests 'org.opensearch.action.search.SearchScrollAsyncActionTests' \
  :server:internalClusterTest --tests 'org.opensearch.search.scroll.SearchScrollResourceUsageHeaderIT'
```

```sh
git apply "$REPRO/backports/24005.patch"
./gradlew -Dtests.seed=726A3EAE347685F8 -Dtests.jvms=1 \
  :server:test --tests 'org.opensearch.search.SearchServiceTests' \
  :server:internalClusterTest --tests 'org.opensearch.search.scroll.ScrollShardResourceUsageHeaderIT'
```

For a negative control, install **just the tests** in a third, unmodified 2.19.0 checkout. The following command should fail on stock. The unit test injects two header values before the failure callback. The integration tests check the header visible at scroll completion and the headers sent from data nodes.

```sh
for pr in 23866 24005; do
  git apply --include='server/src/test/*' --include='server/src/internalClusterTest/*' \
    "$REPRO/backports/$pr.patch"
done
./gradlew --continue -Dtests.seed=726A3EAE347685F8 -Dtests.jvms=1 \
  :server:test --tests 'org.opensearch.action.search.TransportSearchScrollActionTests' \
  :server:internalClusterTest --tests 'org.opensearch.search.scroll.*ResourceUsageHeaderIT'
```

The 2.19.0 Gradle configuration points Spotless at an Eclipse mirror that returned HTTP 404 during this run. If configuration fails there, use the default Eclipse source by temporarily changing `eclipse().withP2Mirrors(...).configFile` to `eclipse().configFile` in `gradle/formatting.gradle`. We used this local workaround only for the 2.19.0 source tests. Both published patches leave Gradle unchanged.

## Saved data

[Raw runs](../results/backports/runs.jsonl.gz) · [Every measurement window](../results/backports/summary.csv) · [Header checks](../results/backports/roles.csv) · [Checksums](../results/backports/SHA256SUMS)

The gzip file contains one JSON record per timed task in execution order. It follows the [original measurement schema](../latency/README.md#evidence-and-calculation) and adds the round, position and server JAR hash. The `label` field identifies the stock setting or PR number. The reporter checks build identity, setting, order, progress, header counts, scheduled search slots and task completion. It calculates paired differences by subtracting the control's late p95 in the same round before taking a median.

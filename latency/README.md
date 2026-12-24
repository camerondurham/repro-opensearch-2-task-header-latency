# Does scroll progress affect other searches?

Use a coordinating-only node and a separate data node. Make the update-by-query (UBQ) long by requesting **many pages**. One slow query or a sleep creates few opportunities to carry headers forward. A separate read index avoids changing the data under the search probe.

To compare both proposed upstream fixes with tracking still enabled, see the [independent 2.19.0 backports](../backports/). That experiment repeats the same workload with fresh stock on/off controls.

## Run it

From the repository root on Linux x86-64, use a non-root account with Python 3.10+, curl, tar and about 2 GiB of free disk. Allow memory for two 512 MiB heaps plus native allocations and the OS. The saved run used four CPUs of quota, 16 GiB of memory available, Python 3.12 and the bundled JDK 21.0.6.

```sh
python3 latency/run.py          # stock on, then off
python3 latency/run.py --full   # both orders, live switch and cleanup, also needs patch
```

Pick one. The default starts two disposable nodes on random loopback ports, prints the comparison and saves samples under `results/run-*/`. It accepts no cluster URL. The runner checks the SHA-256 of the [OpenSearch minimal tarball](https://artifacts.opensearch.org/releases/core/opensearch/2.19.0/opensearch-min-2.19.0-linux-x64.tar.gz) before extracting it. Use `--archive PATH` to reuse a local copy. The full run also downloads one pinned Java source file from GitHub.

To check the **saved** results offline, run these two commands.

```sh
(cd results/tracking && sha256sum -c SHA256SUMS)
python3 latency/report.py results/tracking --verify
```

To regenerate the [PNG](../figures/tracking.png) and [SVG](../figures/tracking.svg) with Matplotlib 3.10.8, run `python3 latency/plot.py results/tracking figures/tracking`.

## What the test measures

1. Seed an untouched six-shard index with 2,048 documents. Through the coordinator, schedule 80 small, constant term searches per second across four persistent HTTP connections. Each search must succeed on all six shards and find 292 documents. The request cache is disabled.
2. Apply `task_resource_tracking.enabled` as a transient setting and check it locally on both nodes. Run a separate synchronous, 24-document UBQ to count literal `TASK_RESOURCE_USAGE` response headers. This small request avoids HTTP client header limits.
3. Run one asynchronous UBQ against a fresh two-shard index with 2,000 documents. Use `scroll_size=1`, one slice and `requests_per_second=100`. Poll task progress and the coordinator's local transport counters roughly four times per second. Keep searching before, during and after the task.
4. Compare searches over the same **update counts** in each run. Look for rising p95 and outbound bytes per update with tracking on, followed by recovery when the task ends. Low, stable bytes per update on the same workload with tracking off provide a control. Use the header check to test cleanup deterministically. Avoid a hard millisecond threshold for CI.

Each invocation unpacks the distribution once in temporary storage. The two nodes share the staged JDK but get private copies of the server, configuration, data and logs. No node or index survives a cluster restart.

Each cluster gets a 700-update unthrottled warm-up. Both nodes use two processors, a 512 MiB heap and no plugins. All test indices use zero replicas, disabled periodic refresh and async translog durability. The fixture refreshes each seed explicitly and sets the QueryGroupTask logger to ERROR on both nodes. These settings are for disposable data only.

## Results across three launches

![Search p95 and coordinator traffic during a fresh update-by-query with tracking on and off. Bars show medians across five runs per setting and dots show individual runs.](../figures/tracking.png)

On one Linux x86-64 host we ran the full test, the default test, then the full test again. Each full test ran **on, off, off, on** in one stock cluster, then switched tracking off during a fifth UBQ. Two more tasks ran with tracking on and the cleanup patch in a new cluster. The default test ran **on, off**. Each row below is an adjacent pair on stock nodes. The off and on columns refer to fresh tasks throughout.

| Launch and order | Early p95 on / off (ms) | Late p95 on / off (ms) | Late p99 on / off (ms) | UBQ on / off (s) |
|---|---:|---:|---:|---:|
| full1 · on → off | 8.726 / 6.263 | 13.454 / 5.755 | 24.051 / 13.307 | 45.40 / 23.80 |
| full1 · off → on | 5.361 / 4.541 | 11.336 / 4.095 | 17.720 / 12.356 | 43.33 / 22.44 |
| quick · on → off | 9.046 / 4.439 | 14.169 / 12.791 | 22.601 / 30.190 | 46.95 / 25.80 |
| full2 · on → off | 11.744 / 9.502 | 18.181 / 4.032 | 34.367 / 8.433 | 56.23 / 24.33 |
| full2 · off → on | 9.428 / 5.030 | 15.597 / 5.952 | 25.936 / 14.760 | 52.52 / 23.63 |

**Early** covers the first 500 updates and **late** covers the last 500. The figure uses one p95 per band per run and takes the median across runs for each setting. Each run gets equal weight. Absolute times varied. In particular, the quick off run had a late spike and worse p99 than the on run. The initial pre-task latency also differed across runs.

## What changed mid-task

- **Fresh tasks.** The median of run-level p95s rose from 9.046 to 14.169 ms with tracking on and from 5.030 to 5.755 ms with tracking off. After completion, the medians were 5.073 and 4.097 ms. The coordinator sent 0.402, 1.214, 2.025 and 2.829 MB/update across the four bands with tracking on. With tracking off it stayed near 2.3 KB/update. These are node-wide transport counters, including traffic from searches. The metric does not isolate header bytes. The 24-document check returned 47 header lines with tracking on, and zero with it off.
- **Live switch.** The last polls before disabling tracking reported 1,001 and 1,010 updates. Outbound traffic leveled near 1.64 and 1.65 MB/update for the rest of the respective tasks. Late p95 was 10.621 and 11.208 ms. Existing values may survive the switch. These runs provide no evidence for an immediate latency reset.
- **Header cleanup.** The full test compiled the server change in [proposed-fix.patch](../proposed-fix.patch) into the coordinator only. The data node stayed stock. With tracking on, all four checks returned zero headers. Across the four patched runs the median late p95 was 7.13 ms and the median late traffic was 2.81 KB/update. One patched run still had a second-quarter spike (13.516 ms p95, 88.641 ms p99) and elevated client scheduling lag. We did not isolate its cause.

All 16 tasks updated 2,000 documents in 2,000 batches without failures, retries or version conflicts. Median late throughput was 31.9 updates/s with tracking on and 84.4 with it off. The same configured throttle allowed different actual rates because [the worker adds delay to processing time](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/index/reindex/WorkerBulkByScrollTaskState.java#L221-L238). This synthetic stress test magnifies page count. JVM warm-up, task duration and machine load can influence latency. The patched runs used separate JVMs and ran last. For a different test with matched throughput, see the [earlier campaign](../results/performance/).

## Which fix to evaluate

[Issue #18245](https://github.com/opensearch-project/OpenSearch/issues/18245) reports excessive headers on delete-by-query. The common mechanism is a saved response context that [merges distinct values](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/common/util/concurrent/ThreadContext.java#L790-L808) and [serializes them on subsequent sends](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/common/util/concurrent/ThreadContext.java#L921-L936). If each page adds a fixed number of values, per-page work can grow linearly and cumulative copying can grow quadratically.

As of 2026-12-17, two open PRs target `main`.

- [#23866](https://github.com/opensearch-project/OpenSearch/pull/23866) removes the header on the coordinator before scroll success or failure callbacks. This is the same strategy as the local patch and covers older emitting data nodes.
- [#24005](https://github.com/opensearch-project/OpenSearch/pull/24005) stops data nodes from writing unused scroll-phase headers. Its tests also check that ordinary search phases still produce resource usage.

The cleanup runs on this page used the original local patch. The [four-way comparison](../backports/) tests each upstream change separately on 2.19.0. The inspected 2.19 branch still [writes the header in scroll phases](https://github.com/opensearch-project/OpenSearch/blob/6cd6301be2b2ba03ee274204b2334871f4a77a3e/server/src/main/java/org/opensearch/search/SearchService.java#L784-L814) and [delegates without cleanup](https://github.com/opensearch-project/OpenSearch/blob/6cd6301be2b2ba03ee274204b2334871f4a77a3e/server/src/main/java/org/opensearch/action/search/TransportSearchScrollAction.java#L70-L111).

[#23917](https://github.com/opensearch-project/OpenSearch/pull/23917) addresses [#23916](https://github.com/opensearch-project/OpenSearch/issues/23916), an accounting race during refresh. [#21230](https://github.com/opensearch-project/OpenSearch/pull/21230) optimizes serialization. Neither change limits the number of retained scroll headers.

## Evidence and calculation

[Numeric samples and SHA-256 manifest](../results/tracking/) · [Every band, including p50, p99 and server took](../results/tracking/summary.csv)

The full1, quick and full2 directories correspond to the launches above. The data come entirely from the local synthetic workload. Each gzip JSON file stores the fixture, validated UBQ result, count from the separate header check, and three arrays. Times are monotonic microseconds relative to that run's probe schedule.

- `probes` holds [slot, start, finish, server took in ms]. Slot *i* is due at *i* × 12,500 µs. The runner fails on a search error.
- `progress` holds [poll start, poll end, updated, cumulative transport tx bytes, cumulative rx bytes]. The task and stats requests are sequential, so the deltas are approximate.
- `switches` holds [change start, verification end, last observed updated count] for a live change.

For each 500-update band, use slots due from the end of the first poll in the band up to, but excluding, the start of its last poll. After the switch, start at the first poll following verification. Exclude gaps between bands. The before window ends at UBQ submission and the after window spans 2.9 seconds from the completed poll. Include the full latency of each assigned request even if it finishes later. Percentiles use nearest rank on finish minus start. The CSV separately reports p99 start delay (`lag99_ms`). The reporter rejects missing scheduled slots through recovery. It divides counter deltas by the corresponding increase in updated documents.

# Supporting experiments

The first row links to the measurements behind the [main chart](../README.md). Each subsequent row covers a separate experiment. Run the commands below from the repository root.

| Question | Method and results | Data |
|---|---|---|
| Does the slowdown recur on a second task? | [2.19 maintenance branch, four rounds](../backports/branch.md) | [First task](backports/branch/summary.csv) · [Second task](backports/branch/repeat.csv) |
| Does each backport work independently? | [2.19.0, eight rounds](../backports/README.md) | [Search latency and traffic](backports/summary.csv) · [Node placement](backports/roles.csv) |
| What if tracking changes halfway through a task? | [Fresh tasks](../latency/README.md#results-across-three-launches) · [Live switches](../latency/README.md#what-changed-mid-task) | [Tracking on and off](tracking/summary.csv) |
| How many headers survive a scroll? | [Single-node check](#count-headers-on-one-node) | [HTTP responses](stock/) |
| What happens at matched update rates? | [Earlier cleanup experiment](#proposed-cleanup-and-performance-evidence) | [Late p99 samples](performance/) |

## Count headers on one node

This test counts `TASK_RESOURCE_USAGE` lines on the final HTTP response. Each line contains a task ID and CPU and memory usage. The test holds the document count at 128 and changes the scroll page size. It measures header retention only.

### Reproduce

Use native Linux x86-64, Python 3.10+, Bash, curl and the Docker CLI. The [wrapper](../run-reproduction.sh) requires access to the default local Docker daemon through its Unix socket. It refuses to run if any containers exist, even stopped ones. Unset Docker endpoint, context and TLS overrides.

Allow space for the [pinned image](stock/REPORT.md) (about 1.45 GB unpacked) plus Docker overhead. The container uses two CPUs, a 2 GiB memory-and-swap limit, a 512 MiB JVM heap and a 256 MiB data tmpfs. Leave additional memory for the host.

```sh
./run-reproduction.sh
```

The wrapper pulls the image if needed and runs [`reproduce.py`](../reproduce.py). It saves and verifies a new `results/run-<unique-id>` directory. The reproducer uses a separate owner UUID to identify and remove its own container. It checks for an empty daemon before and after the run. See the [saved container log](stock/container.log) and [receipt](stock/receipt.json).

To check the saved run offline without Docker or HTTP, use the same validator.

```sh
python3 reproduce.py --verify results/stock
```

## Stock result

| Request | Header lines | Updated documents | Batches | Revision sum after request |
|---|---:|---:|---:|---:|
| Ordinary search | 0 | — | — | 0 (initial) |
| Update-by-query, scroll 16 | 8 | 128 | 8 | 128 |
| Update-by-query, scroll 1 | 128 | 128 | 128 | 256 |
| Same update-by-query, scroll 1 | 128 | 128 | 128 | 384 |

All three update requests completed without reported failures. The final two requests both returned 128 lines. The counts show growth with the number of batches within a request. They give no evidence of growth across requests. The [report](stock/REPORT.md) and [manifest](stock/evidence-manifest.json) describe what was retained and how to verify it.

## Why scroll continuations can carry earlier entries

1. [`TaskResourceTrackingService`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/tasks/TaskResourceTrackingService.java#L283-L325) updates the current resource header. [`ThreadContext`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/common/util/concurrent/ThreadContext.java#L322-L365) saves response headers and [merges distinct values on restoration](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/common/util/concurrent/ThreadContext.java#L790-L808).
2. [`TransportService`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/transport/TransportService.java#L978-L979) captures a restorable response context. [`ScrollableHitSource`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/index/reindex/ScrollableHitSource.java#L120-L135) requests the next page after each asynchronous response.
3. [`SearchTaskRequestOperationsListener`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/action/search/SearchTaskRequestOperationsListener.java#L27-L37) clears the header when an ordinary search succeeds or fails. The inspected [`SearchScrollAsyncAction`](https://github.com/opensearch-project/OpenSearch/blob/fd9a9d90df25bea1af2c6a85039692e815b894f5/server/src/main/java/org/opensearch/action/search/SearchScrollAsyncAction.java#L288-L309) has no equivalent cleanup.

A separate diagnostic sampled the response context in `doStartNextScroll`, just before `client.searchScroll`. Across 128 calls, the unpatched context held 0 through 127 distinct values. With the [original cleanup patch](../proposed-fix.patch), it held zero. This hook observes one point in the scroll lifecycle. It cannot isolate how much CPU time or network traffic the retained values account for.

![Final header counts by page size and the number of distinct values seen before each scroll continuation](../figures/accumulation.svg)

## Proposed cleanup and performance evidence

The [original patch](../proposed-fix.patch) removes only `TASK_RESOURCE_USAGE` before calling the scroll listener. That lets the caller capture the next continuation after cleanup. The producer, generic `ThreadContext` and other headers are unchanged. Plugins and cancellation paths that bypass the callback still need review.

An earlier three-node experiment compared this patch with a baseline at the same target rate of 225 updates/s. Both builds kept tracking on and used the same experimental pacing code. The four runs followed a single ABBA sequence (baseline, cleanup, cleanup, baseline). This experiment is separate from the [two independent backports](../backports/README.md).

![Late search p99 for the baseline and original cleanup patch in one matched-rate experiment](../figures/late-search-latency.svg)

Late search p99 fell **69.5%** in the first pair and **at least 61.1%** in the second. One missing search in the second pair accounts for the bound. This single sequence cannot establish an unmodified stock baseline or predict a production speedup. The earlier unpaced run was inconclusive.

The [published samples and method](performance/README.md) cover only the 150,000–180,000 update window. The full-task [chart in the README](../README.md) comes from a separate experiment with coverage before, during and after each task. See the [figure follow-up](https://github.com/camerondurham/repro-opensearch-2-task-header-latency/issues/1).

To recompute the older p99 values offline, run the following command.

```sh
python3 results/performance/recompute_late_p99.py
```

## Source pin, license, and support

The source links above refer to [OpenSearch 2.19.0 at fd9a9d9](https://github.com/opensearch-project/OpenSearch/tree/fd9a9d90df25bea1af2c6a85039692e815b894f5), which includes the ordinary search changes in [#16532](https://github.com/opensearch-project/OpenSearch/pull/16532) and [#16536](https://github.com/opensearch-project/OpenSearch/pull/16536).

[Questions for maintainers](../SUPPORT.md) · [Apache License 2.0](../LICENSE.txt) · [Notices](../NOTICE.txt)

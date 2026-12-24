# Search latency during update-by-query

On OpenSearch 2.19, a long `_update_by_query` can slow searches on **a different index**. With `task_resource_tracking.enabled=true`, the coordinator forwards a growing list of [`TASK_RESOURCE_USAGE` headers](results/README.md#why-scroll-continuations-can-carry-earlier-entries) from earlier scroll pages.

![Search p95 rises during both tasks and drops afterward on stock OpenSearch 2.19.9-SNAPSHOT with tracking on. Tracking off and each independent backport show much flatter curves on the second task.](figures/branch.png)

With tracking on (orange), median search p95 rose from **5.82 to 15.39 ms** during the second task, then fell to 4.11 ms. With tracking off (blue), it stayed near 5 ms.

**Each fix ran separately with tracking on.** In the last 500 updates, p95 was 4.38 ms with [#23866](https://github.com/opensearch-project/OpenSearch/pull/23866) and 4.96 ms with [#24005](https://github.com/opensearch-project/OpenSearch/pull/24005).

## Check the saved results offline

Run [`./verify-offline.sh`](verify-offline.sh) with Bash, Python 3.10+, `tar` and `sha256sum` to run the same checks as CI. This recomputes the published summaries without downloads, Docker or a live cluster.

## Run one round on 2.19.0

Run as a non-root user on Linux x86-64 with Python 3.10+, curl, tar and GNU patch. Each case uses a fresh two-node cluster on your machine.

```sh
python3 latency/backports.py
```

[Reproduce the 2.19.9-SNAPSHOT chart](backports/branch.md) · [2.19.0 results and patches](backports/README.md) · [Supporting experiments](results/README.md)

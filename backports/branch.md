# Both fixes also work on the 2.19 maintenance branch

**Each backport lowered late search p95 in all four rounds, both on the first task and on a repeat in the same JVMs.** We built stock OpenSearch 2.19.9-SNAPSHOT at [6cd6301](https://github.com/opensearch-project/OpenSearch/commit/6cd6301be2b2ba03ee274204b2334871f4a77a3e) and applied [#23866](23866.patch) and [#24005](24005.patch) in separate working trees. Both patches kept task resource tracking enabled. Stock with tracking disabled provides the reference for a flat latency curve.

![On the second task, stock search p95 climbs from about 6 to 15 ms with tracking on. Both backports and tracking off stay close to 5 ms.](../figures/branch.png)

## First task and repeat

The two tasks share a cluster. Each row reports medians over four clusters. Search times are in milliseconds. Early and late cover the first and last 500 updates. The traffic column counts all bytes sent by the coordinator per update in the late window, in decimal units.

| Task | Build | Tracking | Early p95 | Late p95 | Late p99 | Late traffic | Task time |
|---|---|---|---:|---:|---:|---:|---:|
| First | Stock | On | 8.87 | 15.64 | 23.91 | 2.83 MB | 52.5 s |
| First | Stock | Off | 7.35 | 5.52 | 13.96 | 2.34 KB | 24.8 s |
| First | #23866 | On | 8.33 | 5.35 | 21.60 | 2.75 KB | 25.0 s |
| First | #24005 | On | 12.34 | 8.06 | 26.90 | 2.62 KB | 26.0 s |
| Repeat | Stock | On | 5.82 | 15.39 | 22.83 | 2.84 MB | 51.3 s |
| Repeat | Stock | Off | 4.98 | 4.90 | 16.19 | 2.28 KB | 23.2 s |
| Repeat | #23866 | On | 5.29 | 4.38 | 10.26 | 2.70 KB | 23.6 s |
| Repeat | #24005 | On | 5.39 | 4.96 | 16.29 | 2.50 KB | 24.2 s |

**The second task makes the effect easier to see.** Median stock-on p95 rose from 5.82 to 15.39 ms during the task and fell to 4.11 ms after completion. The p95 of OpenSearch's own `took` values rose from 4 to 11.5 ms, while both patches and stock off ended at 3 ms. Across the four quarters, the coordinator sent 0.40, 1.22, 2.02 and 2.84 MB per update with stock tracking on. Both backports stayed below 3 KB per update in each quarter's median. The separate 24-document header check returned 47 `TASK_RESOURCE_USAGE` lines every time on stock with tracking on and zero in all other conditions.

**The first task was more variable.** In round 2, late p95 with #24005 was 14.78 ms on the first task and 5.15 ms on the repeat. Each patch had higher late p99 than stock on in two of four first tasks. Both had lower late p99 in all four repeats. #23866 had lower late p95 than #24005 in two first tasks and three repeats. Four rounds on a single host give little basis for ranking the patches. The [placement checks](README.md#which-node-needs-the-fix) distinguish their behavior more clearly.

## What changed from the release comparison

We used the same [workload, poller, windows and first four run orders](README.md#what-is-held-constant) as on 2.19.0. Each of the 16 fresh two-node clusters completed a discarded 700-update warm-up with tracking enabled. Each measured task then ran 2,000 one-document updates at a requested 100 batches/s. Four connections scheduled 80 searches per second in total against a separate, untouched six-shard index.

Patched warm-ups finished faster, so we also repeated the measured task after the recovery probes. We kept the JVMs and tracking setting, then seeded new indices for the update and header check. This tests how sensitive the result is to prior work. JVM compilation, cache state and elapsed time can still differ. We report the first task, its paired repeat and the 2.19.0 release results separately.

All 64,000 measured updates completed without retries, failures or version conflicts. The 32 tasks recorded 96,015 searches, of which 92,862 fell inside the 192 measurement windows. The [window rules](../latency/README.md#evidence-and-calculation) exclude the gaps between polls at each boundary.

| Task | Per-window data | Raw measurements |
|---|---|---|
| First | [summary.csv](../results/backports/branch/summary.csv) | [runs.jsonl.gz](../results/backports/branch/runs.jsonl.gz) |
| Repeat | [repeat.csv](../results/backports/branch/repeat.csv) | [repeat.jsonl.gz](../results/backports/branch/repeat.jsonl.gz) |

## Build the maintenance branch locally

The [2.19.0 experiment](README.md) is the quickest way to rerun the comparison. This second check builds the actual [2.19 branch at 6cd6301](https://github.com/opensearch-project/OpenSearch/tree/6cd6301be2b2ba03ee274204b2334871f4a77a3e). It uses three separate working trees and uncommitted patches so all three binaries report the same base revision. Use JDK 21, git, a Linux x86-64 host and an empty working directory outside this repo. Set `REPRO` to the absolute path of this repository.

```sh
commit=6cd6301be2b2ba03ee274204b2334871f4a77a3e
git init stock
git -C stock remote add origin https://github.com/opensearch-project/OpenSearch.git
git -C stock fetch --depth 1 origin "$commit"
git -C stock checkout --detach FETCH_HEAD
for pr in 23866 24005; do
  git -C stock worktree add --detach "../port-$pr" HEAD
  git -C "port-$pr" apply --index "$REPRO/backports/$pr.patch"
done

(cd stock && ./gradlew :distribution:archives:no-jdk-linux-tar:assemble)
for pr in 23866 24005; do
  (cd "port-$pr" && ./gradlew :server:jar)
done

python3 "$REPRO/latency/backports.py" --rounds 4 --branch-builds \
  stock/distribution/archives/no-jdk-linux-tar/build/distributions/*.tar.gz \
  port-23866/server/build/distributions/opensearch-2.19.9-SNAPSHOT.jar \
  port-24005/server/build/distributions/opensearch-2.19.9-SNAPSHOT.jar
```

Use trusted locally built inputs. The runner uses the stock archive for both nodes. It supplies JDK 21.0.6 from the verified 2.19.0 release to every JVM. Each patched condition replaces only the server JAR on both nodes. The runner compares every class against stock and checks that the differences are confined to the classes from the relevant source files, including their nested classes. It also requires a matching base revision over HTTP and verifies the actual JAR on each node. The [build receipt](../results/backports/branch/branch.json) records the hashes used for these measurements. Build metadata such as timestamps can make the hashes of new builds differ.

To verify the saved results from the repro root, run the following. Matplotlib is needed only for plotting.

```sh
python3 latency/backports.py --verify results/backports/branch --rounds 4
python3 latency/plot_backports.py results/backports/branch figures/branch --rounds 4
```

## Test the source changes

[Selected test counts](../results/backports/tests.csv) come from Gradle's XML reports. With the coordinator patch, 43 tests passed. With the data-node patch, 80 passed. Each build ran all 37 integration tests in the scroll package, including the respective new header test and the existing failing-node scenarios. The unit suites differ because the patches touch different components. No selected tests were skipped.

To run the same suites, use the working trees above.

```sh
(cd port-23866 && ./gradlew -Dtests.seed=726A3EAE347685F8 -Dtests.jvms=1 \
  :server:test --tests 'org.opensearch.action.search.TransportSearchScrollActionTests' \
               --tests 'org.opensearch.action.search.SearchScrollAsyncActionTests' \
  :server:internalClusterTest --tests 'org.opensearch.search.scroll.*')

(cd port-24005 && ./gradlew -Dtests.seed=726A3EAE347685F8 -Dtests.jvms=1 \
  :server:test --tests 'org.opensearch.search.SearchServiceTests' \
  :server:internalClusterTest --tests 'org.opensearch.search.scroll.*')
```

Of 7,721 compiled classes in the stock server JAR, #23866 changed one. #24005 changed seven, all from `SearchTransportService.java` or `SearchService.java`. The only other changed entry in either archive was the build manifest. Swapping the two patched JAR arguments made the runner reject them before starting any nodes.

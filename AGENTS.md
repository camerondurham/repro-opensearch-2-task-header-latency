# Checking this reproduction

- Start with `./verify-offline.sh` for the published numbers and offline tests. No Docker, downloads or JVMs are needed. For a targeted rerun, use the relevant command in that script.
- When agents split a review, share the command, revision and result for routine checks on the same checkout. Repeat when the inputs change or an independent check is the point of the review.
- Run live experiments only for questions the saved data cannot answer. Use one driver at a time on a host: competing JVMs or builds can affect the measured latency. Both latency runners accept `--archive PATH` to reuse the pinned release download and still check its hash.
- Preserve the workload, fresh clusters, treatment order and validation gates for comparisons. Keep new runs separate from the retained evidence under `results/`.

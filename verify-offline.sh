#!/usr/bin/env bash
# Recompute the published numbers without starting Docker or OpenSearch.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

set -x
if compgen -G 'latency/test_*.py' >/dev/null; then
    python3 -m unittest discover -s latency
fi
python3 reproduce.py --verify results/stock
python3 results/performance/recompute_late_p99.py

(cd results/tracking && sha256sum -c SHA256SUMS)
python3 latency/report.py results/tracking --verify

(cd results/backports && sha256sum -c SHA256SUMS)
python3 latency/backports.py --rounds 8 --roles --verify results/backports
python3 latency/backports.py --rounds 4 --verify results/backports/branch

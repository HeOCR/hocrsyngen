#!/usr/bin/env bash
set -euo pipefail
umask 077
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
mkdir -p runtime keep out
trap 'rm -rf runtime' EXIT
(
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv
    python3 -m venv runtime/venv
    source runtime/venv/bin/activate
    python -m pip install -q requests huggingface_hub pyarrow
    python in/leaf_catalog.py keep "$@"
) &
child=$!
if wait "$child"; then
    printf 'leaf catalogue complete\n' > keep/status.txt
else
    printf 'leaf catalogue stopped with exit code %s\n' "$?" > keep/status.txt
    tail -30 out/job.log > keep/diagnostic.txt
fi
tar -cf out/output.tar keep

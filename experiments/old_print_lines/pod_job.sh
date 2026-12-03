#!/usr/bin/env bash
# Run from /heocr. The detached supervisor returns only out/output.tar.
set -euo pipefail
umask 077
unset HF_TOKEN HUGGING_FACE_HUB_TOKEN
export OMP_NUM_THREADS=1 OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 GIT_TERMINAL_PROMPT=0

mkdir -p keep out runtime/models
trap 'rm -rf runtime' EXIT
(
    set -e
    printf 'installing dependencies\n' > keep/job-status.txt
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tesseract-ocr python3-venv git curl
    python3 -m venv runtime/venv
    source runtime/venv/bin/activate
    git init -q runtime/heocr
    git -C runtime/heocr fetch -q --depth=1 https://github.com/HeOCR/heocr.git a7f19bf29b5af9e336945cf39ff8eed858b67760
    git -C runtime/heocr checkout -q --detach FETCH_HEAD
    python -m pip install -q ./runtime/heocr opencv-python-headless huggingface_hub pyarrow requests

    printf 'verifying detector models\n' > keep/job-status.txt
    export HEOCR_MODELS="$PWD/runtime/models"
    unset TESSDATA_PREFIX
    python - <<'PY'
from heocr.models import download
from heocr.ocr.tesseract import Tesseract

download('heocr_modern_measured')
download('ppocrv5_mobile_det')
Tesseract.find(model='heocr_modern_measured', psm=3)
PY
    printf 'building data\n' > keep/job-status.txt
    gzip -dc in/approved-candidates.jsonl.gz > runtime/approved.jsonl
    python in/pod_build.py runtime/approved.jsonl in/train-zip-order.json in/layout-priors.json \
      keep runtime/scans --jobs "${CORES:-16}" --acquire-minutes "${ACQUIRE_MINUTES:-290}"
    shopt -s nullglob
    detector="$HEOCR_MODELS/ppocrv5_mobile_det.onnx"
    dev=(keep/real/dev-*.tar)
    synth=(keep/synthetic/pages-*.tar)
    printf 'measuring development pages\n' > keep/job-status.txt
    if (( ${#dev[@]} )); then
        python in/measure_shards.py --onnx "$detector" --local "${dev[@]}" \
          --jobs 3 --output keep/real-development.json
    fi
    if (( ${#synth[@]} )); then
        python in/measure_shards.py --onnx "$detector" --local "${synth[@]}" \
          --jobs 3 --output keep/synthetic-development.json
    fi
    if [[ $(python -c 'import json; print(json.load(open("keep/real/index.json"))["state"])') == complete ]]; then
        python in/summarize.py runtime/approved.jsonl keep/real/index.json keep/synthetic/index.json \
          keep/real-development.json keep/synthetic-development.json runtime/handoff \
          --archive --pr-commit "$(cat in/code-revision.txt)"
        cp runtime/handoff/{PLAN.md,development.md} keep/
    fi
) &
child=$!
if wait "$child"; then
    printf 'job steps completed\n' > keep/job-status.txt
else
    printf 'job stopped with exit code %s\n' "$?" >> keep/job-status.txt
fi
tar -cf out/output.tar keep
test "$(stat -c '%s' out/output.tar)" -le 2147483648

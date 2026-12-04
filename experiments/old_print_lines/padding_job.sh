#!/usr/bin/env bash
set -euo pipefail
umask 077
export OMP_NUM_THREADS=1 OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 GIT_TERMINAL_PROMPT=0
unset HF_TOKEN HUGGING_FACE_HUB_TOKEN
mkdir -p runtime keep out
trap 'rm -rf runtime' EXIT

(
    printf 'fetching the pinned private corpus\n' > keep/status.txt
    python3 in/fetch_archive.py /heocr/.oldprint-input runtime/corpus.tar \
      1537331200 3b95d68ae6aaabbe345a54a8e7405c0b7868ca252de1501dc6149ef4fc16fd34
    tar -xf runtime/corpus.tar -C runtime --wildcards 'keep/real/dev-*.tar' 'keep/synthetic/pages-*.tar'
    rm runtime/corpus.tar
    printf 'installing HeOCR\n' > keep/status.txt
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv git tesseract-ocr
    python3 -m venv runtime/venv
    source runtime/venv/bin/activate
    git init -q runtime/heocr
    git -C runtime/heocr fetch -q --depth=1 https://github.com/HeOCR/heocr.git a7f19bf29b5af9e336945cf39ff8eed858b67760
    git -C runtime/heocr checkout -q --detach FETCH_HEAD
    python -m pip install -q './runtime/heocr[crnn]' opencv-python-headless huggingface_hub pyarrow requests rapidfuzz
    export HEOCR_MODELS="$PWD/runtime/models"
    python -c 'from heocr.models import download; download("ppocrv5_mobile_det"); download("heocr_modern_measured")'

    model="$HEOCR_MODELS/ppocrv5_mobile_det.onnx"
    models=("$model")
    if [[ -n ${WEIGHTS_SHA:-} ]]; then
        python in/fetch_archive.py /heocr/.oldprint-weights runtime/weights.tar "$WEIGHTS_SIZE" "$WEIGHTS_SHA"
        mkdir runtime/trained
        tar -xf runtime/weights.tar -C runtime/trained keep/weights
        shopt -s nullglob
        trained=(runtime/trained/keep/weights/*.onnx)
        test "${#trained[@]}" -gt 0
        models+=("${trained[@]}")
    fi
    references=()
    books=()
    development=(runtime/keep/real/dev-*.tar)
    pointed_shards=()
    if [[ -f in/pointed-reviewed.json ]]; then
        cp in/pointed-reviewed.json keep/pointed-reviewed.json
        if python in/pointed_shard.py in/pointed-reviewed.json runtime/pointed.tar; then
            tar -xOf runtime/pointed.tar mark-review.json > keep/mark-review.json
            tar -xOf runtime/pointed.tar references.json > runtime/references.json
            references+=(--references runtime/references.json)
            development+=(runtime/pointed.tar)
            pointed_shards+=(runtime/pointed.tar)
            mapfile -t books < <(python -c 'import json; print("\n".join(p["book"] for p in json.load(open("in/pointed-reviewed.json")) if p["reader_eligible"]))')
        else
            printf 'pointed source acquisition stopped\n' > keep/pointed-status.txt
        fi
    fi
    if [[ -f /heocr/.oldprint-reader ]]; then
        printf 'measuring development reading\n' > keep/status.txt
        python in/fetch_archive.py /heocr/.oldprint-reader runtime/reader.onnx "$READER_SIZE" "$READER_SHA"
        python in/read_compare.py keep/recognition.json --reader runtime/reader.onnx --reader-sha "$READER_SHA" \
          --books "$DEV_BOOK" "${books[@]}" --jobs 3 --detectors "${models[@]}" --shards "${development[@]}" "${references[@]}"
    fi
    printf 'scoring ink padding\n' > keep/status.txt
    if (( ${#pointed_shards[@]} )); then
        python in/measure_padding.py keep/pointed-padding.json --onnx "${models[@]}" --jobs 3 --shards "${pointed_shards[@]}"
    fi
    python in/measure_padding.py keep/real-padding.json --onnx "${models[@]}" --jobs 3 --shards runtime/keep/real/dev-*.tar
    python in/measure_padding.py keep/synthetic-padding.json --onnx "${models[@]}" --jobs 3 --shards runtime/keep/synthetic/pages-*.tar
    printf 'padding measurement complete\n' > keep/status.txt
) &
child=$!
if wait "$child"; then
    true
else
    printf 'stage stopped with exit code %s\n' "$?" >> keep/status.txt
    tail -50 out/job.log > keep/diagnostic.txt
fi
tar -cf out/output.tar keep

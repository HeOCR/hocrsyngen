#!/usr/bin/env bash
set -euo pipefail
umask 077
export OMP_NUM_THREADS=1 OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 GIT_TERMINAL_PROMPT=0
unset HF_TOKEN HUGGING_FACE_HUB_TOKEN
mkdir -p runtime keep/weights out
trap 'rm -rf runtime' EXIT

(
    printf 'fetching the pinned private corpus\n' > keep/status.txt
    python3 in/fetch_archive.py /heocr/.oldprint-input runtime/corpus.tar \
      1537331200 3b95d68ae6aaabbe345a54a8e7405c0b7868ca252de1501dc6149ef4fc16fd34
    tar -xf runtime/corpus.tar -C runtime keep/real keep/synthetic
    rm runtime/corpus.tar

    printf 'installing PaddleOCR\n' > keep/status.txt
    if [[ ${USE_CPU:-0} == 1 ]]; then
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv git curl libgl1
    fi
    python3 -m venv runtime/bootstrap
    runtime/bootstrap/bin/pip install -q uv
    export UV_CACHE_DIR="$PWD/runtime/uv-cache" UV_PYTHON_INSTALL_DIR="$PWD/runtime/uv-python"
    runtime/bootstrap/bin/uv venv --python 3.11 runtime/venv
    source runtime/venv/bin/activate
    config_args=()
    if [[ ${USE_CPU:-0} == 1 ]]; then
        runtime/bootstrap/bin/uv pip install paddlepaddle==3.2.1
        config_args+=(--cpu)
    else
        runtime/bootstrap/bin/uv pip install paddlepaddle-gpu==3.2.1 \
          --index https://www.paddlepaddle.org.cn/packages/stable/cu126/
    fi
    git init -q runtime/paddleocr
    git -C runtime/paddleocr fetch -q --depth=1 https://github.com/PaddlePaddle/PaddleOCR.git 5cf92330404ea5860077b488557bdce2268e980e
    git -C runtime/paddleocr checkout -q --detach FETCH_HEAD
    runtime/bootstrap/bin/uv pip install -r runtime/paddleocr/requirements.txt \
      'opencv-python<4.12' 'opencv-contrib-python<4.12' 'numpy<2' huggingface_hub \
      'paddle2onnx==2.1.0' 'setuptools==80.9.0' onnxruntime
    python - <<'PY'
import os
import paddle

paddle.set_device('cpu' if os.environ.get('USE_CPU') == '1' else 'gpu:0')
assert float((paddle.ones((1,)) + 1).item()) == 2
PY

    printf 'packing page supervision\n' > keep/status.txt
    python in/prepare_paddle.py runtime/packed runtime/keep/real/*.tar runtime/keep/synthetic/pages-*.tar --size 1536
    rm -r runtime/keep
    curl -fsSL --retry 2 -o runtime/mobile.pdparams \
      https://paddle-model-ecology.bj.bcebos.com/paddlex/official_pretrained_model/PP-OCRv5_mobile_det_pretrained.pdparams
    echo '7e2e3b0bd5bbdcb0b842cb92aaacc2852f80299a4858b8767a45bd0c6e955648  runtime/mobile.pdparams' | sha256sum -c -
    python in/configure_paddle.py runtime/paddleocr/configs/det/PP-OCRv5/PP-OCRv5_mobile_det.yml \
      runtime/packed runtime/mobile.pdparams runtime/oldprint.yml "${config_args[@]}"
    cp runtime/oldprint.yml keep/

    printf 'fine-tuning PP-OCRv5 mobile\n' > keep/status.txt
    export CUDA_VISIBLE_DEVICES=0 PYTHONPATH="$PWD/runtime/paddleocr"
    if [[ ${USE_CPU:-0} == 1 ]]; then
        export OMP_NUM_THREADS=12 MKL_NUM_THREADS=12 OLDPRINT_CPU_DICE=1
        unset CUDA_VISIBLE_DEVICES OMP_THREAD_LIMIT
    fi
    train_status=0
    timeout --signal=INT --kill-after=30s "${TRAIN_MINUTES:-85}m" \
      python in/train_oldprint.py -c runtime/oldprint.yml || train_status=$?
    printf '%s\n' "$train_status" > keep/training-exit-status.txt
    python in/export_detector.py runtime/paddleocr runtime/oldprint.yml output/heocr-old-print-det keep/weights
    printf 'fine-tune and export complete\n' > keep/status.txt
) &
child=$!
if wait "$child"; then
    true
else
    printf 'stage stopped with exit code %s\n' "$?" >> keep/status.txt
    tail -50 out/job.log > keep/diagnostic.txt
fi
(cd keep && find weights -type f -exec sha256sum {} + > weights.sha256)
tar -cf out/output.tar keep

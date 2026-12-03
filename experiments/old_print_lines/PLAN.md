# Fine-tune PP-OCRv5 mobile for old Hebrew print

Start from PaddleOCR's [full PP-OCRv5 mobile detection checkpoint](https://github.com/PaddlePaddle/PaddleOCR/blob/5cf92330404ea5860077b488557bdce2268e980e/docs/version3.x/pipeline_usage/OCR.en.md), not the generic backbone in the upstream training YAML. Use one secure RTX 4090 with 24 GB VRAM, CUDA 12.6, Python 3.11 and PaddlePaddle GPU 3.2.1. Budget two hours including an early epoch-one checkpoint and enforce a $3 cap. The live 3 December quote was $0.902/hour including disk and $2.03 worst case including startup. Requote at launch.

Use 1,536 × 1,536 input with aspect-preserving downsampling and square padding. Pad complete column sections at their original scale. Batch 4, eight maximum epochs, Adam with 0.00025 initial learning rate, one warmup epoch and a checkpoint every epoch. Use training volumes only, plus the complete training region crops and synthetic training partition. Keep layout, reading order and region labels in the dataset metadata. The DB loss uses the line polygons and excludes unknown pixels from both masks. The packed label file also provides PaddleOCR's `###` ignore polygons.

On the GPU machine, with an authorized Hugging Face token in the environment and `SCRIPT` set to this experiment's absolute location:

```sh
git clone https://github.com/PaddlePaddle/PaddleOCR.git paddleocr
git -C paddleocr checkout 5cf92330404ea5860077b488557bdce2268e980e
python -m pip install paddlepaddle-gpu==3.2.1 -i https://www.paddlepaddle.org.cn/packages/stable/cu126/
python -m pip install -r paddleocr/requirements.txt huggingface_hub pyarrow PyYAML
hf download HeOCR/old-hebrew-print-line-pages --repo-type dataset --revision "$DATA_REV" \
  --include 'v1/real/*.tar' --include 'v1/synthetic/pages-*.tar' --local-dir corpus
python "$SCRIPT/prepare_paddle.py" packed corpus/v1/real/*.tar corpus/v1/synthetic/pages-*.tar --size 1536
curl -fsSLo mobile.pdparams https://paddle-model-ecology.bj.bcebos.com/paddlex/official_pretrained_model/PP-OCRv5_mobile_det_pretrained.pdparams
echo '7e2e3b0bd5bbdcb0b842cb92aaacc2852f80299a4858b8767a45bd0c6e955648  mobile.pdparams' | sha256sum -c -
python "$SCRIPT/configure_paddle.py" paddleocr/configs/det/PP-OCRv5/PP-OCRv5_mobile_det.yml packed mobile.pdparams oldprint.yml
CUDA_VISIBLE_DEVICES=0 PYTHONPATH="$PWD/paddleocr" python "$SCRIPT/train_oldprint.py" -c oldprint.yml
```

Set `DATA_REV` to the immutable release revision listed with the internal results in the private dataset. The loader has no spatial augmentation after the area maps and labels are packed. Export each checkpoint and pass the ONNX file and its SHA-256 to `measure_shards.py --onnx ... --onnx-sha256 ... --local corpus/v1/real/dev-*.tar --output ...`. Compare known lines found, lines cut and cross-column merges, by layout and region. Sweep crop padding separately from detector weights using the synthetic mark coordinates and check that wider crops preserve column separation. Keep track of latency at the existing 1,440-pixel size and try 1,536 on the same pages.

Export the chosen detector to ONNX, pin its hash and load it through `heocr.ocr.pieces.Detector` in an opt-in old-print segmentation route for scans and photos. Reuse the native-coordinate crop and line recognizer interfaces. Keep reading order separate and fall back to the current route if loading or detection fails. Leave registered test evaluation to its owner.

# 模型目录（不随源码仓库分发）

源码仓库**不包含**任何模型文件，请按下面的方式自行下载并放到对应目录。
GUI 与 `app/paths.py` 会自动读取这些相对路径，移动程序目录后无需修改配置。

## OCR 模型（必需）

```
models/
├─ det/     # ch_PP-OCRv4_det_infer
│  ├─ inference.pdmodel
│  └─ inference.pdiparams
├─ rec/     # ch_PP-OCRv4_rec_infer
└─ cls/     # ch_ppocr_mobile_v2.0_cls_infer
```

下载（PaddleOCR 官方源）：

* https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_det_infer.tar
* https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_rec_infer.tar
* https://paddleocr.bj.bcebos.com/dygraph_v2.0/ch/ch_ppocr_mobile_v2.0_cls_infer.tar

解压后把目录重命名为 `det`、`rec`、`cls`。详细步骤见 `docs/BUILD.md`。

## 语音模型（可选，默认关闭）

```
models/asr/
├─ tiny/    # faster-whisper tiny（约 72 MB）
├─ base/    # faster-whisper base（约 138 MB）
└─ small/   # faster-whisper small（约 464 MB，可选）
```

每个目录至少需要：`model.bin`、`config.json`、`tokenizer.json`、`vocabulary.txt`。

国内可用镜像下载（以 tiny 为例，base/small 替换路径中的 `tiny`）：

```bat
curl -L -o model.bin          https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/model.bin
curl -L -o config.json         https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/config.json
curl -L -o tokenizer.json      https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/tokenizer.json
curl -L -o vocabulary.txt      https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/vocabulary.txt
```

模型缺失、下载失败或路径不可读时，语音阶段会自动跳过，OCR 结果不受影响。

## 许可

模型权重与 PaddleOCR 的许可见 `THIRD_PARTY_NOTICES.md`。

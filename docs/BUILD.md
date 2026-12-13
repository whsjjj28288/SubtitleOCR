# 打包与复现说明

本目录说明如何从零复现便携包 `SubtitleOCR_portable_asr.zip`，以及如何重新打包。

## 1. 目标形态

```
SubtitleOCR/
├─ start.bat / start.sh / run.py
├─ app/                 源码
├─ runtime/             内置 Python 3.11 + 全部依赖（约 1 GB）
├─ tools/               ffmpeg.exe + ffprobe.exe
├─ models/              det / rec / cls（OCR）与 asr/{tiny,base}（语音）目录
├─ docs/ README.md requirements.txt
└─ build_portable.bat   重新打包脚本
```

运行时通过 `start.bat` 使用 `runtime\pythonw.exe -m app.main` 启动，不依赖系统 Python / FFmpeg。

## 2. 准备运行时（只做一次）

以下命令在项目根目录执行（PowerShell / CMD 均可）：

```bat
rem 2.1 下载 Python 3.11 独立版（这里用 uv，也可用 python.org 安装包自定义目录安装）
uv python install 3.11
uv python find 3.11
robocopy "<uv python 路径>" "build\runtime" /E

rem 2.2 安装依赖（国内建议镜像）
set UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
uv pip install --system --break-system-packages --python build\runtime\python.exe ^
  PySide6==6.7.3 paddlepaddle==2.6.2 paddleocr==2.7.3 protobuf==3.20.3 ^
  numpy==1.26.4 opencv-python-headless==4.10.0.84 pillow rapidfuzz pandas openpyxl pyyaml psutil ^
  faster-whisper==1.1.1 opencc-python-reimplemented==0.1.7
```

注意点：

* `paddlepaddle 2.6.2` 必须配 `protobuf==3.20.3`，否则导入会报 `Descriptors cannot be created directly`；
* `paddleocr` 会顺带装 `opencv-python/opencv-contrib 4.6`，与 headless 4.10 共存没问题；
* Paddle 在 `import paddle` 时会尝试创建 `~/.cache/paddle/dataset`，如失败可手动创建或忽略（`app/main.py` 已做容错）。

## 3. 准备 FFmpeg

把静态版 `ffmpeg.exe`、`ffprobe.exe` 放到 `tools/`。
本项目对版本无特殊要求，能解码 H.264/H.265 即可。

## 4. 准备离线 OCR 模型

```bat
mkdir build\models_dl
curl -L -o build\models_dl\det.tar https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_det_infer.tar
curl -L -o build\models_dl\rec.tar https://paddleocr.bj.bcebos.com/PP-OCRv4/chinese/ch_PP-OCRv4_rec_infer.tar
curl -L -o build\models_dl\cls.tar https://paddleocr.bj.bcebos.com/dygraph_v2.0/ch/ch_ppocr_mobile_v2.0_cls_infer.tar
```

解压后把 `ch_PP-OCRv4_det_infer/` 重命名为 `models/det`，`rec`、`cls` 同理。
目录内应有 `inference.pdmodel` 与 `inference.pdiparams`。

`app/ocr_utils.py` 会显式传入 `det_model_dir / rec_model_dir / cls_model_dir`，
即使不启用方向分类也会传 `cls_model_dir`，避免 PaddleOCR 联网下载。

### 语音模型（可选）

语音辅助使用 faster-whisper 的 CTranslate2 模型，放在 `models/asr/<档位>/`，每个目录至少包含
`model.bin / config.json / tokenizer.json / vocabulary.txt`：

```bat
rem 国内可用 hf-mirror 镜像
curl -L -o build\asr\tiny_model.bin https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/model.bin
curl -L -o build\asr\tiny_config.json https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/config.json
curl -L -o build\asr\tiny_tokenizer.json https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/tokenizer.json
curl -L -o build\asr\tiny_vocabulary.txt https://hf-mirror.com/Systran/faster-whisper-tiny/resolve/main/vocabulary.txt
```

base 同理（把 `tiny` 换成 `base`），重命名去掉前缀后放入 `models/asr/tiny|base`。
`small` 约 464MB，本包已随附；如体积敏感可删除 `models/asr/small`，程序会自动回退。

## 5. 冒烟测试（打包前必须）

```bat
set SUBOCR_DATA_DIR=%CD%\build\test_data
build\runtime\python.exe -m compileall -q app
build\runtime\python.exe build\test_ocr.py
build\runtime\python.exe build\test_pipeline.py balanced --force
build\runtime\python.exe build\test_hard.py balanced
build\runtime\python.exe build\test_asr.py base
build\runtime\python.exe build\test_asr_extra.py
build\runtime\python.exe -m app.main --selftest build\test_media\test_subtitle.mp4 --out build\selftest_out --shots build\shots
```

期望：单帧 OCR 有中文输出；流水线 10 条字幕；困难样本准确率 > 90%；selftest 打印
`SELFTEST_SEGMENTS 10` 并导出 4 个文件。

## 6. 生成 zip

```bat
build_portable.bat
```

脚本会：

1. 校验 `runtime\python.exe`、`tools\ffmpeg.exe`、`models\det\rec` 是否存在；
2. 复制 `app / runtime / tools / models / start.bat / start.sh / run.py / README.md / requirements.txt / docs` 到
   `dist\SubtitleOCR_portable\`；
3. 删除 `__pycache__`、`*.pyc`、测试数据、`build/`、日志；
4. 调用 `build\make_zip.py` 生成 `SubtitleOCR_portable_asr.zip`（deflate，排除测试缓存）。

## 7. 验收清单

- [ ] 解压到含中文和空格的路径（如 `D:\新建 文件夹\字幕工具`）；
- [ ] 双击 `start.bat`，出现 GUI，主题/动效正常；
- [ ] 打开视频、框选、开始识别，进度卡片显示百分比/帧号/视频位置/ETA；
- [ ] 取消后再次开始能续跑（日志出现「从断点 … 继续扫描」）；
- [ ] 同一视频再次识别命中完整缓存（秒开）；
- [ ] 点击字幕行跳转、编辑文本标记「人工修改」、`Ctrl+S` 保存；
- [ ] 导出 CSV/Excel/SRT/TXT，文件可正常打开；
- [ ] 关闭网络后仍可启动与识别（离线）；
- [ ] 用 `grep` 确认源码/脚本无写死绝对路径（`C:\Users\...`）。

## 8. 体积参考

| 部分 | 大小 |
|---|---|
| runtime（Python + PySide6 + Paddle + faster-whisper + 依赖） | ~1.2 GB |
| tools（ffmpeg + ffprobe，静态版） | ~322 MB |
| models（PP-OCRv4 mobile det/rec/cls + asr tiny/base/small） | ~697 MB |
| 源码/文档 | < 1 MB |
| **zip 压缩后** | 约 1.1~1.3 GB（取决于压缩级别） |

如体积敏感，可进一步删除 `runtime/Lib/site-packages` 中确认不用的包，
但**每次删除后都要重新跑第 5 节的冒烟测试**。
本次已删除：WebEngine/Qml/Quick/3D/Designer/Pdf 等 Qt 模块、pip、Python 头文件、
pymupdf/pdf2docx/onnxruntime/visualdl/matplotlib 等未使用的依赖。

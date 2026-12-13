# 第三方组件与许可说明

本项目源码采用 MIT License（见 `LICENSE`）。运行时会用到以下第三方组件，
它们**不随源码仓库分发**，需要按 `docs/BUILD.md` 自行安装/下载，并遵守各自许可：

| 组件 | 用途 | 许可 |
|---|---|---|
| PaddleOCR / PP-OCRv4 模型 | 图像字幕 OCR | Apache-2.0 |
| PaddlePaddle | OCR 推理运行时 | Apache-2.0 |
| faster-whisper | 语音识别封装 | MIT |
| CTranslate2 | 语音推理运行时 | MIT |
| Whisper / Systran faster-whisper 模型 | 语音模型权重 | MIT（模型卡以 Hugging Face 页面为准） |
| PySide6 / Qt | 桌面 UI | LGPL-3.0（PySide6 商业许可可选） |
| FFmpeg | 抽帧 / 转码 | 本项目的静态构建启用了 GPL 组件，分发时请遵守 GPL；如自行替换为 LGPL 构建，请一并替换许可说明 |
| OpenCV | 图像处理 | Apache-2.0 |
| NumPy | 数值计算 | BSD-3-Clause |
| RapidFuzz | 文本相似度 | MIT |
| OpenCC (opencc-python-reimplemented) | 繁转简 | Apache-2.0 |
| pandas | 数据处理依赖 | BSD-3-Clause |
| openpyxl | Excel 导出 | MIT |

## 分发便携包时

`SubtitleOCR_portable_asr.zip` 内含 Python 运行时、PaddleOCR、faster-whisper、
FFmpeg 与模型文件，体积较大。对外分发时请：

1. 保留本文件与 `LICENSE`；
2. 随包附带 FFmpeg 的 `COPYING.GPLv3`（或其构建自带的许可文件）；
3. 遵守 PySide6/Qt 的 LGPL 动态链接要求（本项目以动态库形式使用 Qt）；
4. 模型权重以各自模型卡声明的许可为准。

## 数据集与视频

本项目不附带任何测试视频、影视素材或用户视频。请只处理你拥有版权或已获授权的视频。

# 参与开发

## 环境

* Windows 10/11（便携包目标平台）
* Python 3.11（PaddlePaddle 2.6.2 的兼容性最好）
* 依赖：`pip install -r requirements.txt`

## 目录约定

* `app/`：源码（`ui/` 为界面层）
* `build/`：打包与自测脚本；`build/runtime` 为本地便携运行时，**不入库**
* `models/`、`tools/`：离线模型与 FFmpeg，**不入库**（见各自 README）
* `tests/`：纯逻辑单元测试，不需要 Qt/Paddle

## 本地运行

```bat
python -m app.main
```

需要 `tools/ffmpeg.exe`、`models/det|rec|cls`；语音功能另需 `models/asr/<tiny|base|small>`。
获取方式见 `docs/BUILD.md`。

## 测试

```bat
python -m compileall -q app
python -m unittest discover -s tests -v
```

端到端自测（需先准备测试视频与模型）：

```bat
python build\make_test_video.py
python build\test_pipeline.py balanced --force
python build\test_asr.py base
```

## 提交规范

* 不要提交 `runtime/`、`models/`、`tools/*.exe`、`*.zip`、测试视频与缓存；
* 新增 UI 控件请沿用 `app/ui/theme.py` 的色板与圆角，不要引入默认 Qt 样式；
* 修改 OCR/ASR 主流程时，请说明对缓存键（`cache_utils`）的影响；
* PR 请附上：改动目的、测试方式、对低配性能的影响（如适用）。

## 报告问题

请提供：

1. Windows 版本、CPU、内存；
2. `data/logs/app.log` 中相关片段（不要包含隐私视频路径可自行打码）；
3. 视频规格（分辨率、帧率、是否有音轨）、选择的档位与语音模型；
4. 复现步骤与预期结果。

请勿上传受版权保护的视频；如需示例，用 `build/make_test_video.py` 生成。

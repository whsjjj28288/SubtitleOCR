# 工具目录（不随源码仓库分发）

把 FFmpeg 的 Windows 静态构建放到本目录：

```
tools/
├─ ffmpeg.exe
└─ ffprobe.exe
```

要求：

* 能在无系统 FFmpeg 的机器上独立运行（静态构建即可）；
* 支持 H.264/H.265 解码与 PCM 输出（本项目用 `-f rawvideo` 抽帧、`-acodec pcm_s16le` 抽音频）；
* 版本没有硬性要求，建议 6.x 及以上。

`app/paths.py` 会优先使用本目录的 `ffmpeg.exe`，找不到时回退系统 `PATH`。
便携包与分发 zip 中已内置；从源码运行时需要自己放置。

## 许可

FFmpeg 的许可见 `THIRD_PARTY_NOTICES.md`。若使用启用了 GPL 组件的构建，
对外分发时需要一并遵守 GPL。

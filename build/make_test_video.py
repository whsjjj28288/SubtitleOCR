"""生成自测视频：静态背景 + 移动装饰 + 10 句中文字幕（每句约 3.2 秒）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "test_media"
OUT.mkdir(parents=True, exist_ok=True)
FONT = "font.ttc"

PHRASES = [
    "大家好，欢迎收看本期节目",
    "今天我们聊聊本地字幕识别",
    "所有处理都在你的电脑上完成",
    "视频不会上传到任何服务器",
    "框选字幕区域后即可开始识别",
    "静态画面会自动跳过，节省时间",
    "识别结果可以导出为 SRT 字幕",
    "也可以导出 CSV 或 Excel 表格",
    "支持人工校对，修改后自动标记",
    "感谢观看，记得点赞收藏",
]

START = 0.6
DUR = 3.2
GAP = 0.45


def build_filter() -> str:
    parts = [
        "drawbox=x='mod(t*130,1360)-160':y=70:w=200:h=110:color=0x4f8cff@0.45:t=fill",
        "drawbox=x='1180-mod(t*90,1400)':y=300:w=90:h=260:color=0x22d3ee@0.28:t=fill",
    ]
    for i, phrase in enumerate(PHRASES):
        txt = OUT / f"line_{i}.txt"
        txt.write_text(phrase, encoding="utf-8")
        start = START + i * (DUR + GAP)
        end = start + DUR
        safe = str(txt).replace("\\", "/").replace(":", "\\:")
        parts.append(
            "drawtext=fontfile='{}':textfile='{}':fontsize=44:fontcolor=white:"
            "borderw=2:bordercolor=black@0.85:x=(w-text_w)/2:y=600:"
            "enable='between(t,{:.3f},{:.3f})'".format(FONT, safe, start, end)
        )
    return "[0:v]" + ",".join(parts) + "[v]"


def main() -> int:
    duration = START + len(PHRASES) * (DUR + GAP) + 1.5
    out = OUT / "test_subtitle.mp4"
    cmd = [
        str(ROOT / "tools" / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x0B1220:s=1280x720:r=25:d={duration:.2f}",
        "-filter_complex", build_filter(),
        "-map", "[v]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
        str(out),
    ]
    print("生成视频:", out)
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        print(proc.stderr.decode("utf-8", "replace")[-3000:])
        return proc.returncode
    print("完成:", out, round(out.stat().st_size / 1024 / 1024, 2), "MB", round(duration, 1), "s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

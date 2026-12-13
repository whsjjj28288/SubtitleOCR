"""生成困难样本：繁忙彩色背景 + 噪点 + 移动亮条穿过字幕，用于压力测试 OCR。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "test_media"
OUT.mkdir(parents=True, exist_ok=True)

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
START, DUR, GAP = 0.6, 3.2, 0.45


def main() -> int:
    parts = ["hue=h='t*18':s=1.35", "eq=contrast=1.15:brightness=0.02", "noise=alls=13:allf=t+u"]
    # 移动亮条：模拟舞台灯光扫过字幕区域
    parts.append("drawbox=x='mod(t*520,1700)-260':y=560:w=150:h=120:color=0xffe066@0.55:t=fill")
    for i, phrase in enumerate(PHRASES):
        txt = OUT / f"hard_{i}.txt"
        txt.write_text(phrase, encoding="utf-8")
        start = START + i * (DUR + GAP)
        end = start + DUR
        parts.append(
            "drawtext=fontfile=font.ttc:textfile='{}':fontsize=40:fontcolor=white:"
            "borderw=2:bordercolor=black@0.9:x=(w-text_w)/2:y=600:"
            "enable='between(t,{:.3f},{:.3f})'".format(txt.name, start, end)
        )
    duration = START + len(PHRASES) * (DUR + GAP) + 1.5
    out = OUT / "test_hard.mp4"
    cmd = [
        str(ROOT / "tools" / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=25:duration={duration:.2f}",
        "-vf", ",".join(parts),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
        str(out),
    ]
    print("生成困难样本:", out)
    proc = subprocess.run(cmd, capture_output=True, cwd=str(OUT))
    if proc.returncode != 0:
        print(proc.stderr.decode("utf-8", "replace")[-2500:])
        return proc.returncode
    print("完成:", out, round(out.stat().st_size / 1024 / 1024, 2), "MB", round(duration, 1), "s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

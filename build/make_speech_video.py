"""用 Windows SAPI 生成与字幕同时间轴的中文语音，并合成带音轨的测试视频。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "build" / "test_media"
PHRASES = [
    "大家好，欢迎收看本期节目",
    "今天我们聊聊本地字幕识别",
    "所有处理都在你的电脑上完成",
    "视频不会上传到任何服务器",
    "框选字幕区域后即可开始识别",
    "静态画面会自动跳过，节省时间",
    "识别结果可以导出为SRT字幕",
    "也可以导出CSV或Excel表格",
    "支持人工校对，修改后自动标记",
    "感谢观看，记得点赞收藏",
]
START, DUR, GAP = 0.6, 3.2, 0.45
TOTAL = START + len(PHRASES) * (DUR + GAP) + 1.5


def synthesize() -> list[Path]:
    script = MEDIA / "sapi.ps1"
    header = [
        "Add-Type -AssemblyName System.Speech",
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
        "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono)",
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
        "try { $s.SelectVoice('Microsoft Huihui Desktop') } catch {}",
        "$s.Rate = 1",
    ]
    lines = []
    for i, text in enumerate(PHRASES):
        wav = MEDIA / f"speech_{i}.wav"
        lines.append(
            "$s.SetOutputToWaveFile('{}', $fmt); $s.Speak('{}'); $s.SetOutputToNull()".format(
                str(wav).replace("'", "''"), text.replace("'", "''")
            )
        )
    script.write_text("\n".join(header + lines + ["$s.Dispose()"]) + "\n", encoding="utf-8-sig")
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        check=True,
        capture_output=True,
    )
    wavs = [MEDIA / f"speech_{i}.wav" for i in range(len(PHRASES))]
    # SAPI 的 WAV 写入在进程退出后才完全落盘，这里轮询等待文件就绪
    import time

    for wav in wavs:
        for _ in range(200):
            if wav.exists() and wav.stat().st_size > 2048:
                break
            time.sleep(0.1)
    return wavs


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        [str(ROOT / "tools" / "ffprobe.exe"), "-v", "error", "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True,
    )
    data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
    return float((data.get("format") or {}).get("duration") or 0.0)


def main() -> int:
    MEDIA.mkdir(parents=True, exist_ok=True)
    wavs = [MEDIA / f"speech_{i}.wav" for i in range(len(PHRASES))]
    if not all(w.exists() and w.stat().st_size > 2048 for w in wavs):
        wavs = synthesize()
    print("语音合成完成:", [round(probe_duration(w), 2) for w in wavs])

    inputs = ["-f", "lavfi", "-i", f"anullsrc=r=16000:cl=mono:d={TOTAL:.2f}"]
    filters = []
    for i, wav in enumerate(wavs):
        inputs += ["-i", str(wav)]
        delay_ms = int(round((START + i * (DUR + GAP)) * 1000))
        filters.append(
            f"[{i + 1}:a]aresample=16000,aformat=channel_layouts=mono,adelay={delay_ms}[a{i}]"
        )
    mix_inputs = "[0:a]" + "".join(f"[a{i}]" for i in range(len(wavs)))
    filters.append(f"{mix_inputs}amix=inputs={len(wavs) + 1}:normalize=0:duration=first[mix]")

    mixed = MEDIA / "speech_mix.wav"
    cmd = [str(ROOT / "tools" / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error"]
    cmd += inputs
    cmd += ["-filter_complex", ";".join(filters), "-map", "[mix]", "-ac", "1", "-ar", "16000", str(mixed)]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        print(proc.stderr.decode("utf-8", "replace")[-2000:])
        return 1

    out = MEDIA / "test_speech.mp4"
    cmd = [
        str(ROOT / "tools" / "ffmpeg.exe"), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(MEDIA / "test_subtitle.mp4"),
        "-i", str(mixed),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        print(proc.stderr.decode("utf-8", "replace")[-2000:])
        return 1
    print("完成:", out, round(out.stat().st_size / 1024 / 1024, 2), "MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""本地语音识别（faster-whisper / CTranslate2，CPU int8）。

设计原则
--------
* 纯离线：模型放在 ``models/asr/<tiny|base|small>``，不联网下载；
* 可选：任何失败（无音轨、模型缺失、依赖缺失、解码异常）都返回 ``skipped`` 结果，
  绝不抛给 OCR 主流程；
* 独立缓存：音频 wav 按视频指纹缓存，转写结果按「视频指纹 + 模型 + 语言」缓存；
* 分段流式：长音频按 10 分钟切块读取，避免一次性把整段音频塞进内存；
* 可取消：每识别完一段检查取消事件，已完成的段落保留。

faster-whisper 的模型目录在中文路径下也可能打不开（CTranslate2 使用窄字符路径），
这里与 OCR 一样采用「相对路径 + 临时工作目录」策略。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .paths import app_root, cache_root, ffmpeg_path, hide_console_kwargs, models_dir

LOG = logging.getLogger(__name__)

MODEL_CHOICES = ("tiny", "base", "small")
MODEL_LABELS = {"tiny": "tiny · 最快", "base": "base · 均衡", "small": "small · 最准"}
LANGUAGE_CHOICES = ("auto", "zh", "en")
LANGUAGE_LABELS = {"auto": "自动", "zh": "中文", "en": "英文"}
ASR_ENGINE_VERSION = 5
CHUNK_SECONDS = 600.0
CHUNK_OVERLAP = 0.5


_T2S = None


def to_simplified(text: str) -> str:
    """繁体转简体；OpenCC 不可用时原样返回。"""
    global _T2S
    if not text:
        return text
    try:
        if _T2S is None:
            import opencc

            _T2S = opencc.OpenCC("t2s")
        return _T2S.convert(text)
    except Exception:
        return text


class AsrUnavailable(RuntimeError):
    pass


class AsrCancelled(Exception):
    pass


@dataclass
class AsrSegment:
    start: float
    end: float
    text: str
    probability: float = 0.0
    no_speech: float = 0.0
    language: str = ""
    model: str = ""
    words: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "probability": round(self.probability, 4),
            "no_speech": round(self.no_speech, 4),
            "language": self.language,
            "model": self.model,
            "words": self.words,
        }


@dataclass
class AsrResult:
    segments: list[AsrSegment] = field(default_factory=list)
    language: str = ""
    language_probability: float = 0.0
    model: str = ""
    duration: float = 0.0
    cached: bool = False
    skipped_reason: str = ""
    cancelled: bool = False
    audio_path: str = ""
    elapsed: float = 0.0

    @property
    def ok(self) -> bool:
        return bool(self.segments) and not self.skipped_reason


def asr_models_dir() -> Path:
    return models_dir() / "asr"


def installed_models() -> dict[str, Path]:
    """返回已安装的语音模型目录（含 model.bin 才算）。"""
    result: dict[str, Path] = {}
    root = asr_models_dir()
    for name in MODEL_CHOICES:
        path = root / name
        if (path / "model.bin").exists():
            result[name] = path
    return result


def available_models() -> list[str]:
    return list(installed_models().keys())


def pick_model(requested: str) -> tuple[str, Path] | None:
    """按请求档位取模型；缺失时按 base → tiny → 任意已安装 回退。"""
    models = installed_models()
    if not models:
        return None
    order = [requested] if requested in models else []
    for fallback in ("base", "tiny", "small"):
        if fallback in models and fallback not in order:
            order.append(fallback)
    name = order[0]
    return name, models[name]


def parse_language(value: str) -> str | None:
    value = (value or "auto").lower()
    if value in ("zh", "en"):
        return value
    return None


class AsrCache:
    """视频级语音缓存：音频与转写结果分开存。"""

    def __init__(self, video_path: str) -> None:
        stat = Path(video_path).stat() if Path(video_path).exists() else None
        identity = {
            "path": os.path.normcase(os.path.abspath(video_path)),
            "size": stat.st_size if stat else 0,
            "mtime": int(stat.st_mtime) if stat else 0,
            "engine": ASR_ENGINE_VERSION,
        }
        raw = json.dumps(identity, sort_keys=True)
        self.video_hash = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        self.root = cache_root() / "_asr" / self.video_hash
        self.audio_path = self.root / "audio_16k.wav"

    def prepare(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)

    def result_path(self, model: str, language: str) -> Path:
        return self.root / f"{model}_{language}.json"

    def read_result(self, model: str, language: str) -> dict | None:
        path = self.result_path(model, language)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("complete") is not True:
                return None
            return data
        except Exception:
            LOG.exception("读取语音缓存失败: %s", path)
            return None

    def write_result(self, model: str, language: str, payload: dict) -> None:
        path = self.result_path(model, language)
        tmp = path.with_suffix(".json.tmp")
        try:
            self.prepare()
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            LOG.exception("写入语音缓存失败: %s", path)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def clear(self) -> None:
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)


def _run_ffmpeg(cmd: list[str], timeout: float = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        **hide_console_kwargs(),
    )


def extract_audio(
    video_path: str,
    cache: AsrCache,
    cancel_event: threading.Event | None = None,
    duration: float = 0.0,
) -> tuple[Path | None, str]:
    """用 FFmpeg 抽出 16k 单声道 wav，带缓存。返回 (路径, 跳过原因)。"""
    ff = ffmpeg_path()
    if not ff:
        return None, "未找到 FFmpeg"
    cache.prepare()
    target = cache.audio_path
    if target.exists() and target.stat().st_size > 1024:
        return target, ""
    cmd = [
        ff, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-i", video_path,
        "-vn", "-sn", "-dn",
        "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
        str(target),
    ]
    started = time.perf_counter()
    try:
        proc = _run_ffmpeg(cmd, timeout=max(300.0, duration * 3 + 300))
    except subprocess.TimeoutExpired:
        LOG.warning("提取音频超时: %s", video_path)
        return None, "提取音频超时"
    if cancel_event is not None and cancel_event.is_set():
        raise AsrCancelled()
    if proc.returncode != 0 or not target.exists() or target.stat().st_size < 1024:
        err = proc.stderr.decode("utf-8", "replace").strip()[:300]
        LOG.warning("提取音频失败: %s", err)
        return None, f"音频提取失败：{err or '无音轨'}"
    LOG.info("音频提取完成: %s (%.1fs, %.1f MB)", target.name,
             time.perf_counter() - started, target.stat().st_size / 1024 / 1024)
    return target, ""


def _wav_info(path: Path) -> tuple[int, int, int, float]:
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        rate = wf.getframerate()
        width = wf.getsampwidth()
        frames = wf.getnframes()
    duration = frames / float(rate or 1)
    return channels, rate, width, duration


def _read_wav_chunk(path: Path, start_sec: float, end_sec: float) -> np.ndarray:
    """从 wav 中读取 [start, end) 的 float32 单声道数据。"""
    channels, rate, width, _duration = _wav_info(path)
    start_frame = max(0, int(start_sec * rate))
    end_frame = max(start_frame, int(end_sec * rate))
    with wave.open(str(path), "rb") as wf:
        wf.setpos(min(start_frame, wf.getnframes()))
        frames = wf.readframes(max(0, end_frame - start_frame))
    if width == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        data = np.frombuffer(frames, dtype=np.uint8).astype(np.float32) / 128.0 - 1.0
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(data)


class AsrEngine:
    """faster-whisper 封装（惰性加载）。"""

    def __init__(self, cfg: dict | None = None) -> None:
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.model_name = str(cfg.get("model", "base") or "base")
        self.language_setting = str(cfg.get("language", "auto") or "auto")
        self.cpu_threads = max(1, int(cfg.get("cpu_threads", 2) or 2))
        self.beam_size = max(1, int(cfg.get("beam_size", 1) or 1))
        self.vad_filter = bool(cfg.get("vad_filter", False))
        self.initial_prompt = str(cfg.get("initial_prompt", "") or "")
        self.compute_type = str(cfg.get("compute_type", "int8") or "int8")
        self._model = None
        self._loaded_name = ""
        self._loaded_path: Path | None = None

    # -- 可用性 -------------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        try:
            import faster_whisper  # noqa: F401
        except Exception as exc:
            return False, f"faster-whisper 不可用：{exc}"
        picked = pick_model(self.model_name)
        if picked is None:
            return False, "未安装语音模型（models/asr/tiny|base|small）"
        return True, ""

    def resolved_model(self) -> tuple[str, Path] | None:
        return pick_model(self.model_name)

    # -- 加载 ---------------------------------------------------------------
    def _load(self) -> None:
        picked = pick_model(self.model_name)
        if picked is None:
            raise AsrUnavailable("未安装语音模型")
        name, path = picked
        if self._model is not None and self._loaded_name == name:
            return
        if not (path / "model.bin").exists():
            raise AsrUnavailable(f"语音模型文件缺失：{path}")
        from faster_whisper import WhisperModel

        old_cwd = None
        load_path = str(path)
        if not _is_ascii(load_path):
            # CTranslate2 在 Windows 上同样受窄字符路径限制
            try:
                old_cwd = os.getcwd()
                os.chdir(app_root())
                load_path = f"models/asr/{name}"
            except Exception:
                old_cwd = None
                load_path = str(path)
            LOG.info("语音模型路径含非 ASCII 字符，改用相对路径加载: %s", load_path)
        started = time.perf_counter()
        try:
            try:
                self._model = WhisperModel(
                    load_path,
                    device="cpu",
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
                    num_workers=1,
                    local_files_only=True,
                )
            except Exception:
                if self.compute_type == "int8":
                    LOG.exception("int8 模型加载失败，回退 float32")
                    self._model = WhisperModel(
                        load_path,
                        device="cpu",
                        compute_type="float32",
                        cpu_threads=self.cpu_threads,
                        num_workers=1,
                        local_files_only=True,
                    )
                else:
                    raise
        finally:
            if old_cwd is not None:
                try:
                    os.chdir(old_cwd)
                except Exception:
                    LOG.exception("恢复工作目录失败")
        self._loaded_name = name
        self._loaded_path = path
        LOG.info("语音模型 %s 加载完成，用时 %.1fs", name, time.perf_counter() - started)

    # -- 转写 ---------------------------------------------------------------
    def transcribe(
        self,
        audio_path: Path,
        on_progress: Callable[[float, int, AsrSegment], None] | None = None,
        cancel_event: threading.Event | None = None,
        language_override: str | None = None,
    ) -> AsrResult:
        self._load()
        assert self._model is not None
        picked = pick_model(self.model_name)
        model_name, model_path = picked if picked else (self.model_name, Path("."))
        lang_override = parse_language(language_override or self.language_setting)
        started = time.perf_counter()

        try:
            channels, rate, width, duration = _wav_info(audio_path)
        except Exception as exc:
            return AsrResult(model=model_name, skipped_reason=f"音频读取失败：{exc}")
        if duration <= 0.2:
            return AsrResult(model=model_name, duration=duration, skipped_reason="音频为空")

        segments: list[AsrSegment] = []
        detected_language = ""
        language_probability = 0.0
        cancelled = False

        chunk = CHUNK_SECONDS
        if duration <= chunk + 1:
            windows = [(0.0, duration)]
        else:
            windows = []
            pos = 0.0
            while pos < duration:
                end = min(duration, pos + chunk)
                windows.append((pos, end))
                if end >= duration:
                    break
                pos = max(pos + 1.0, end - CHUNK_OVERLAP)

        for win_start, win_end in windows:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            audio = _read_wav_chunk(audio_path, win_start, win_end)
            if audio.size == 0:
                continue
            # Whisper 的中文输出默认偏繁体；通过简体提示词引导简体输出。
            prompt = self.initial_prompt if lang_override == "zh" else None
            try:
                seg_iter, info = self._model.transcribe(
                    audio,
                    language=lang_override,
                    beam_size=self.beam_size,
                    vad_filter=self.vad_filter,
                    condition_on_previous_text=False,
                    without_timestamps=False,
                    word_timestamps=True,
                    initial_prompt=prompt,
                )
            except Exception as exc:
                LOG.exception("语音识别失败")
                return AsrResult(segments=segments, model=model_name, duration=duration,
                                 skipped_reason=f"语音识别失败：{exc}", cancelled=cancelled)
            detected_language = getattr(info, "language", "") or detected_language
            language_probability = float(getattr(info, "language_probability", 0.0) or 0.0)
            for seg in seg_iter:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                text = (getattr(seg, "text", "") or "").strip()
                if (lang_override == "zh") or (detected_language == "zh"):
                    text = to_simplified(text)
                abs_start = win_start + float(getattr(seg, "start", 0.0) or 0.0)
                abs_end = win_start + float(getattr(seg, "end", 0.0) or 0.0)
                if abs_end <= abs_start:
                    abs_end = abs_start + 0.2
                if not text:
                    continue
                # 丢弃与上一块重叠区域里重复的段落
                if segments and abs_start < segments[-1].start + 0.05:
                    continue
                avg_logprob = float(getattr(seg, "avg_logprob", -1.0) or -1.0)
                probability = float(math.exp(max(-5.0, min(0.0, avg_logprob))))
                words: list[dict] = []
                for word in getattr(seg, "words", None) or []:
                    word_text = (getattr(word, "word", "") or "").strip()
                    if not word_text:
                        continue
                    if (lang_override == "zh") or (detected_language == "zh"):
                        word_text = to_simplified(word_text)
                    words.append(
                        {
                            "start": round(win_start + float(getattr(word, "start", 0.0) or 0.0), 3),
                            "end": round(win_start + float(getattr(word, "end", 0.0) or 0.0), 3),
                            "word": word_text,
                        }
                    )
                segment = AsrSegment(
                    start=abs_start,
                    end=min(duration, abs_end),
                    text=text,
                    probability=max(0.0, min(1.0, probability)),
                    no_speech=float(getattr(seg, "no_speech_prob", 0.0) or 0.0),
                    language=detected_language,
                    model=model_name,
                    words=words,
                )
                segments.append(segment)
                if on_progress is not None:
                    on_progress(min(1.0, segment.end / max(0.1, duration)), len(segments), segment)
            if cancelled:
                break
            if on_progress is not None:
                on_progress(min(1.0, win_end / max(0.1, duration)), len(segments),
                            segments[-1] if segments else AsrSegment(win_end, win_end, ""))

        elapsed = time.perf_counter() - started
        # 丢弃过短/纯噪声结果
        segments = [s for s in segments if len(s.text.strip()) > 0 and s.end > s.start]
        segments.sort(key=lambda s: s.start)
        LOG.info(
            "语音识别完成: %s, 语言=%s(%.2f), 段落=%d, 音频=%.1fs, 用时=%.1fs%s",
            model_name, detected_language, language_probability, len(segments),
            duration, elapsed, "（已取消，保留部分结果）" if cancelled else "",
        )
        return AsrResult(
            segments=segments,
            language=detected_language,
            language_probability=language_probability,
            model=model_name,
            duration=duration,
            cancelled=cancelled,
            audio_path=str(audio_path),
            elapsed=elapsed,
        )


def _is_ascii(text: str) -> bool:
    try:
        str(text).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


def is_asr_available(cfg: dict) -> tuple[bool, str]:
    engine = AsrEngine(cfg)
    return engine.available()


def load_cached_result(cache: AsrCache, model: str, language: str) -> AsrResult | None:
    data = cache.read_result(model, language)
    if not data:
        return None
    segments = [
        AsrSegment(
            start=float(item.get("start", 0.0)),
            end=float(item.get("end", 0.0)),
            text=str(item.get("text", "")),
            probability=float(item.get("probability", 0.0)),
            no_speech=float(item.get("no_speech", 0.0)),
            language=str(item.get("language", data.get("language", ""))),
            model=str(item.get("model", model)),
            words=list(item.get("words") or []),
        )
        for item in data.get("segments") or []
    ]
    return AsrResult(
        segments=segments,
        language=str(data.get("language", "")),
        language_probability=float(data.get("language_probability", 0.0)),
        model=str(data.get("model", model)),
        duration=float(data.get("duration", 0.0)),
        cached=True,
        audio_path=str(cache.audio_path),
    )


def save_result(cache: AsrCache, model: str, language: str, result: AsrResult) -> None:
    cache.write_result(
        model,
        language,
        {
            "complete": True,
            "model": result.model or model,
            "language": result.language,
            "language_probability": result.language_probability,
            "duration": result.duration,
            "segments": [seg.to_dict() for seg in result.segments],
            "created": time.time(),
            "engine": ASR_ENGINE_VERSION,
        },
    )


def cache_info(video_path: str) -> dict:
    cache = AsrCache(video_path)
    models = installed_models()
    entries = []
    if cache.root.exists():
        for path in cache.root.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                entries.append(
                    {
                        "file": path.name,
                        "model": data.get("model", ""),
                        "language": data.get("language", ""),
                        "segments": len(data.get("segments") or []),
                        "duration": data.get("duration", 0),
                    }
                )
            except Exception:
                continue
    audio_mb = cache.audio_path.stat().st_size / 1024 / 1024 if cache.audio_path.exists() else 0.0
    return {
        "video_hash": cache.video_hash,
        "root": str(cache.root),
        "models": list(models.keys()),
        "entries": entries,
        "audio_mb": round(audio_mb, 1),
    }

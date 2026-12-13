"""处理流水线：扫描抽帧 → 变化检测 → 预处理 → OCR → 去重合并 → 缓存结果。

* 完全独立于 Qt，可在命令行/测试中直接调用；
* 通过回调把进度、日志、阶段变化推给上层（UI 线程只负责渲染）；
* 支持取消、断点续跑、缓存命中；
* 单次解码、流式处理，不会把整段视频读进内存。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from . import (
    align_utils,
    asr_utils,
    dedupe_utils,
    export_utils,
    ocr_utils,
    preprocess_utils,
    video_utils,
)
from .cache_utils import TaskCache
from .perf_utils import PerformanceMonitor
from .progress_utils import (
    STAGE_ALIGN,
    STAGE_ASR,
    STAGE_EXPORT,
    STAGE_MERGE,
    STAGE_OCR,
    STAGE_SCAN,
    ProgressState,
    ProgressTracker,
    UpdateThrottle,
    format_video_clock,
)

LOG = logging.getLogger(__name__)

SAMPLE_INTERVAL = 0.12  # 进度回调节流


class PipelineCancelled(Exception):
    pass


@dataclass
class PipelineOptions:
    video_path: str
    regions: list[video_utils.Region]
    config: dict
    use_cache: bool = True
    force_rerun: bool = False

    @property
    def region_dicts(self) -> list[dict]:
        return [r.to_dict() for r in self.regions]


@dataclass
class PipelineResult:
    video: video_utils.VideoInfo | None
    segments: list[dict]
    raw_records: list[dict]
    perf: dict
    cancelled: bool = False
    from_cache: bool = False
    cache_key: str = ""
    cache_hit_ocr: int = 0
    asr_segments: list[dict] = field(default_factory=list)
    asr_meta: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.video.duration if self.video else 0.0


class Pipeline:
    def __init__(
        self,
        options: PipelineOptions,
        on_progress: Callable[[ProgressState], None] | None = None,
        on_log: Callable[[str], None] | None = None,
        cancel_event=None,
    ) -> None:
        self.opt = options
        self.cfg = options.config
        self.on_progress = on_progress
        self.on_log = on_log
        self.cancel_event = cancel_event
        self._throttle = UpdateThrottle(SAMPLE_INTERVAL)
        weights = dict(self.cfg.get("progress_weights") or {})
        self.tracker = ProgressTracker([STAGE_SCAN, STAGE_OCR, STAGE_MERGE], weights)
        ocr_cfg = dict(self.cfg.get("ocr") or {})
        ocr_cfg["cpu_threads"] = int(self.cfg.get("cpu_threads") or ocr_cfg.get("cpu_threads") or 0)
        self.ocr_cfg = ocr_cfg
        self.perf = PerformanceMonitor(str(self.cfg.get("profile", "balanced")), self.cfg)
        self.scan_fps = min(
            12.0,
            max(0.2, float(self.cfg.get("dense_factor", 3)) / max(0.2, float(self.cfg.get("frame_interval", 1.0)))),
        )
        self._cancelled = False
        self._cache: TaskCache | None = None
        self._scan_segments: list[dict] = []
        self._raw_records: list[dict] = []
        self._duration = 0.0
        self.asr_cfg = dict(self.cfg.get("asr") or {})
        self._asr_segments: list[dict] = []
        self._asr_meta: dict[str, Any] = {"enabled": False, "skipped_reason": ""}
        self._asr_stats: dict[str, Any] = {}
        self._cache_params = {
            "frame_interval": self.cfg.get("frame_interval"),
            "dense_factor": self.cfg.get("dense_factor"),
            "preprocess": self.cfg.get("preprocess") or {},
            "ocr": {
                key: value
                for key, value in (self.cfg.get("ocr") or {}).items()
                if key in ("lang", "use_angle_cls", "det_limit_side_len", "det_limit_type", "engine")
            },
            "scan": {
                "diff_threshold": (self.cfg.get("scan") or {}).get("diff_threshold"),
                "stable_frames": (self.cfg.get("scan") or {}).get("stable_frames"),
            },
            "min_segment_duration": self.cfg.get("min_segment_duration"),
            "profile": self.cfg.get("profile"),
        }

    # ------------------------------------------------------------------
    # 公共入口
    # ------------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancelled or (self.cancel_event is not None and self.cancel_event.is_set())

    def cancel(self) -> None:
        LOG.warning("收到取消请求（当前阶段：%s）", self.tracker.stage)
        self._cancelled = True

    def _log(self, message: str) -> None:
        LOG.info(message)
        self.perf.event(message)
        if self.on_log:
            try:
                self.on_log(message)
            except Exception:
                LOG.exception("日志回调异常")

    def _check_cancel(self) -> None:
        if self.cancelled:
            LOG.info("处理在第 %d 段候选处被用户取消", len(self._scan_segments))
            self._cancelled = True
            raise PipelineCancelled()

    def _emit(self, force: bool = False) -> None:
        if not self.on_progress:
            return
        if force or self._throttle.ready():
            try:
                self.on_progress(self.tracker.snapshot())
            except Exception:
                LOG.exception("进度回调异常")

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def run(self) -> PipelineResult:
        started = time.perf_counter()
        video: video_utils.VideoInfo | None = None
        self.perf.set_meta(
            video=self.opt.video_path,
            scan_fps=round(self.scan_fps, 3),
            cpu_threads=self.ocr_cfg.get("cpu_threads"),
        )
        try:
            with self.perf.stage("probe"):
                video = video_utils.probe_video(self.opt.video_path)
            if video.duration <= 0:
                video.duration = max(1.0, video.nb_frames / max(1.0, video.fps))
            self._duration = video.duration
            self.perf.set_meta(duration=video.duration, profile_label=self.cfg.get("profile_label", ""))
            self._log(f"视频信息：{video.summary()}")
            self._log(
                f"性能档位：{self.cfg.get('profile')}，扫描帧率 {self.scan_fps:.2f} fps，"
                f"OCR 线程 {self.ocr_cfg.get('cpu_threads') or 'auto'}"
            )
            asr_enabled, asr_skip_reason = self._decide_asr(video)
            self._asr_meta = {
                "enabled": bool(asr_enabled),
                "skipped_reason": asr_skip_reason if not asr_enabled else "",
                "model": str(self.asr_cfg.get("model", "base")),
                "language": str(self.asr_cfg.get("language", "auto")),
                "segments": 0,
                "cached": False,
            }
            weights = dict(self.cfg.get("progress_weights") or {})
            plan = [STAGE_SCAN, STAGE_OCR]
            if asr_enabled:
                plan.append(STAGE_ASR)
            plan.append(STAGE_MERGE)
            if asr_enabled:
                plan.append(STAGE_ALIGN)
            self.tracker = ProgressTracker(plan, weights)
            self.perf.set_meta(asr_enabled=asr_enabled, asr_model=self.asr_cfg.get("model"))
            self.perf.set("asr_enabled", 1 if asr_enabled else 0)
            if asr_enabled:
                self._log(
                    f"语音辅助已开启：模型 {self.asr_cfg.get('model')}，"
                    f"语言 {self.asr_cfg.get('language', 'auto')}，线程 {self.asr_cfg.get('cpu_threads', 2)}"
                )
            elif self.asr_cfg.get("enabled"):
                self._log(f"语音辅助未启用：{asr_skip_reason}（OCR 主流程不受影响）")

            self._cache = TaskCache(
                self.opt.video_path,
                self.opt.region_dicts,
                self._cache_params,
                enabled=bool(self.opt.use_cache and (self.cfg.get("cache") or {}).get("enabled", True)),
            )
            if self.opt.force_rerun and self._cache:
                self._cache.clear()
            if self._cache:
                self._cache.prepare(clean=not self._cache.enabled)
                status = self._cache.status()
                LOG.info("缓存状态: %s (%s)", status.state, status.key)
                if status.state == "complete" and self.opt.use_cache:
                    loaded = self._load_cached_result(video)
                    if loaded is not None:
                        return loaded

            segments_scan = self._scan_phase(video)
            self._check_cancel()
            raw_records, segments = self._ocr_phase(video, segments_scan)
            self._check_cancel()
            raw_segments = self._build_raw_segments(segments)
            asr_result = None
            if asr_enabled:
                asr_result = self._asr_phase(video)
                self._check_cancel()
            merged = self._merge_phase(raw_segments)
            if asr_enabled and asr_result is not None and asr_result.segments:
                self._align_phase(merged, asr_result)
            self._apply_asr_meta(merged)
            self.perf.mark_finished()
            report = self.perf.report(video.duration, len(self.opt.regions))
            result = PipelineResult(
                video=video,
                segments=merged,
                raw_records=raw_records,
                perf=report,
                cancelled=False,
                from_cache=False,
                cache_key=self._cache.key if self._cache else "",
                cache_hit_ocr=int(self.perf.counter("cache_hits")),
                asr_segments=list(self._asr_segments),
                asr_meta=dict(self._asr_meta),
                stats={
                    "scan_seconds": round(self.perf.stage_seconds().get("scan", 0.0), 2),
                    "ocr_seconds": round(self.perf.stage_seconds().get("ocr", 0.0), 2),
                    "asr_seconds": round(self.perf.stage_seconds().get("asr", 0.0), 2),
                    "total_seconds": round(time.perf_counter() - started, 2),
                },
            )
            if self._cache:
                self._cache.write_result(
                    {
                        "complete": True,
                        "segments": merged,
                        "raw": raw_records,
                        "perf": report,
                        "asr": {
                            "segments": list(self._asr_segments),
                            "meta": dict(self._asr_meta),
                        },
                        "video": {
                            "path": video.path,
                            "duration": video.duration,
                            "width": video.width,
                            "height": video.height,
                            "fps": video.fps,
                        },
                    }
                )
                self._cache.clear_checkpoint()
            self.tracker.finish()
            self._emit(force=True)
            total = time.perf_counter() - started
            self._log(f"处理完成，总耗时 {total:.1f} 秒，共 {len(merged)} 条字幕")
            return result
        except PipelineCancelled:
            self._cancelled = True
            self.tracker.cancel()
            self._emit(force=True)
            partial = self._partial_segments()
            report = self.perf.report(self._duration, len(self.opt.regions))
            self._log(f"任务已取消，已完成的结果与缓存已保留（已识别 {len(partial)} 条）")
            LOG.warning(
                "PipelineCancelled: stage=%s overall=%.3f candidates=%d ocr_records=%d",
                self.tracker.stage,
                self.tracker.overall,
                len(self._scan_segments),
                len(self._raw_records),
            )
            return PipelineResult(
                video=video,
                segments=partial,
                raw_records=self._raw_records,
                perf=report,
                cancelled=True,
                cache_key=self._cache.key if self._cache else "",
                asr_segments=list(self._asr_segments),
                asr_meta=dict(self._asr_meta),
                stats={"partial": True},
            )
        except Exception:
            LOG.exception("处理失败")
            raise

    def _partial_segments(self) -> list[dict]:
        """取消时用已有 OCR 缓存拼出可用结果。"""
        try:
            if self._cache is None:
                return []
            scan_segments = self._scan_segments or self._cache.read_scan()
            cached = self._cache.read_ocr()
            raw = self._build_raw_segments(scan_segments, records=cached)
            merged = dedupe_utils.merge_segments(
                raw,
                similarity_threshold=float(self.cfg.get("similarity_threshold", 0.82)),
                merge_window=float(self.cfg.get("merge_window", 0.40)),
                min_text_length=int(self.cfg.get("min_text_length", 1)),
                confidence_threshold=float(self.cfg.get("confidence_threshold", 0.62)),
                asr_align_threshold=float(self.asr_cfg.get("align_threshold", 0.45) or 0.45),
            )
            if self._asr_segments:
                align_utils.align_segments(
                    merged,
                    self._asr_segments,
                    align_window=float(self.asr_cfg.get("align_window", 1.2) or 1.2),
                    align_threshold=float(self.asr_cfg.get("align_threshold", 0.45) or 0.45),
                )
                for seg in merged:
                    seg["asr_model"] = self._asr_meta.get("model", "")
                    seg["asr_language"] = self._asr_meta.get("language", "")
            self._apply_asr_meta(merged)
            return merged
        except Exception:
            LOG.exception("组装部分结果失败")
            return []

    # ------------------------------------------------------------------
    # 扫描阶段
    # ------------------------------------------------------------------
    def _scan_phase(self, video: video_utils.VideoInfo) -> list[dict]:
        assert self._cache is not None
        rects = [region.to_rect(video.width, video.height) for region in self.opt.regions]
        union = video_utils.union_rect(rects)
        scan_cfg = dict(self.cfg.get("scan") or {})
        threshold = float(scan_cfg.get("diff_threshold", 2.6))
        min_dur = max(float(self.cfg.get("min_segment_duration", 0.2)), 1.3 / self.scan_fps)
        max_dur = float(self.cfg.get("max_segment_duration", 20.0))
        checkpoint_every = max(30, int(scan_cfg.get("checkpoint_every", 120)))
        threads = int(scan_cfg.get("threads", 2) or 2)
        unstable_after = max(1, int(scan_cfg.get("unstable_switch_after", 3)))
        fallback_interval = max(0.4, float(scan_cfg.get("fallback_interval", 0.9)))
        quality = 92 if self.cfg.get("profile") != "fast" else 88

        existing = self._cache.read_scan() if self.opt.use_cache else []
        resume_time = 0.0
        segments: list[dict] = []
        candidate_index = 0
        if existing:
            segments = existing
            candidate_index = len(existing)
            last = max((float(s.get("end", 0.0)) for s in existing), default=0.0)
            checkpoint = self._cache.read_checkpoint() if self.opt.use_cache else {}
            resume_time = float(checkpoint.get("scan_time") or last)
            if resume_time > 0.05:
                self._log(f"从断点 {format_video_clock(resume_time)} 继续扫描，已有 {len(existing)} 条候选")

        self._scan_segments = segments
        est_frames = video_utils.estimate_frame_count(max(0.0, video.duration - resume_time), self.scan_fps)
        offset_frames = int(round(resume_time * self.scan_fps))
        self.tracker.begin_stage(
            STAGE_SCAN,
            units_total=max(0.001, video.duration),
            frame_total=est_frames + offset_frames,
            video_total=video.duration,
            detail="按区域做帧间差异检测，只对变化帧做 OCR",
        )
        self.tracker.update_stage(
            units_done=resume_time,
            video_time=resume_time,
            frame_index=offset_frames,
            counters={"candidates": len(segments), "resumed": 1 if resume_time > 0 else 0},
        )
        self._emit(force=True)
        self._log(f"开始扫描：区域 {len(rects)} 个，扫描帧率 {self.scan_fps:.2f} fps，差异阈值 {threshold}")

        states: list[_RegionState] = [
            _RegionState(region=i, quality=quality, periodic_interval=fallback_interval)
            for i in range(len(rects))
        ]
        stream = video_utils.FrameStream(
            video.path,
            union,
            self.scan_fps,
            start_time=resume_time,
            threads=threads,
            cancel_event=self.cancel_event,
        )
        scan_index = 0
        last_emit = time.perf_counter()
        scan_started = time.perf_counter()
        last_checkpoint = 0
        last_seen_time = resume_time
        changed_frames = 0

        def emit_candidate(region_index: int, start: float, end: float) -> bool:
            """把当前最佳帧写成一个 OCR 候选；时长不足时返回 False。"""
            nonlocal candidate_index
            st = states[region_index]
            duration = end - start
            if st.best_jpeg is None or duration < min_dur or st.best_sharp <= 0.0:
                return False
            path = self._cache.crop_path(candidate_index, region_index)  # type: ignore[union-attr]
            self._cache.write_crop(path, st.best_jpeg)  # type: ignore[union-attr]
            record = {
                "candidate": candidate_index,
                "region": region_index,
                "frame_index": st.best_frame,
                "time": round((start + end) / 2.0, 3),
                "start": round(start, 3),
                "end": round(end, 3),
                "diff": round(st.last_diff, 2),
                "crop": path.name,
                "sharpness": round(st.best_sharp, 1),
            }
            segments.append(record)
            self._cache.append_scan(record)  # type: ignore[union-attr]
            candidate_index += 1
            return True

        def switch_to_periodic(region_index: int, video_time: float) -> None:
            st = states[region_index]
            st.mode = "periodic"
            st.periodic_prev_t = video_time
            st.short_runs = 0
            self.perf.bump("periodic_regions")
            self._log(
                f"区域 {region_index + 1} 背景变化剧烈，已切换为定时采样"
                f"（每 {st.periodic_interval:.2f} 秒识别一帧，更稳但会更慢）"
            )

        scan_seconds = 0.0
        try:
            with self.perf.stage("scan"):
                for index, t, frame in stream:
                    self._check_cancel()
                    scan_index += 1
                    frame_index = offset_frames + index
                    video_time = float(t)
                    last_seen_time = video_time
                    changed_any = False
                    for region_index, rect in enumerate(rects):
                        st = states[region_index]
                        crop = video_utils.crop_rect(frame, rect, origin=union)
                        if crop.size == 0:
                            continue
                        small = video_utils.to_small_gray(crop)
                        if st.prev_small is None:
                            st.start_run(video_time, crop, small, frame_index)
                            st.periodic_prev_t = video_time
                            st.prev_small = small
                            continue
                        score = video_utils.diff_score(st.prev_small, small)
                        st.last_diff = score

                        if st.mode == "periodic":
                            sharp = preprocess_utils.estimate_sharpness(small)
                            if sharp > st.best_sharp * 1.06:
                                st.update_best(crop, sharp, frame_index)
                            if video_time - st.periodic_prev_t >= st.periodic_interval - 0.5 / self.scan_fps:
                                emit_candidate(region_index, st.periodic_prev_t, video_time)
                                st.start_run(video_time, crop, small, frame_index)
                                st.periodic_prev_t = video_time
                            st.prev_small = small
                            changed_any = True
                            continue

                        if score > threshold:
                            emitted = emit_candidate(region_index, st.seg_start, video_time)
                            st.start_run(video_time, crop, small, frame_index)
                            changed_any = True
                            if not emitted and st.best_jpeg is not None:
                                st.short_runs += 1
                                if st.short_runs >= unstable_after:
                                    switch_to_periodic(region_index, video_time)
                        else:
                            sharp = preprocess_utils.estimate_sharpness(small)
                            if sharp > st.best_sharp * 1.06:
                                st.update_best(crop, sharp, frame_index)
                            if video_time - st.seg_start > max_dur:
                                emit_candidate(region_index, st.seg_start, video_time)
                                st.start_run(video_time, crop, small, frame_index)
                        st.prev_small = small
                    self.perf.bump("frames_scanned")
                    if changed_any:
                        changed_frames += 1
                        self.perf.bump("frames_changed")
                    else:
                        self.perf.bump("static_skipped")
                    if time.perf_counter() - last_emit > 0.15:
                        last_emit = time.perf_counter()
                        self.tracker.update_stage(
                            units_done=min(video_time + 1.0 / self.scan_fps, video.duration),
                            video_time=video_time,
                            frame_index=frame_index,
                            counters={"candidates": len(segments)},
                        )
                        self._emit()
                    if scan_index - last_checkpoint >= checkpoint_every:
                        last_checkpoint = scan_index
                        self._checkpoint_scan(video_time, len(segments))
        finally:
            stream.terminate()
            scan_seconds = time.perf_counter() - scan_started
            final_time = min(video.duration, max(last_seen_time, last_seen_time + 1.0 / self.scan_fps))
            for region_index in range(len(rects)):
                st = states[region_index]
                start = st.periodic_prev_t if st.mode == "periodic" else st.seg_start
                emit_candidate(region_index, start, final_time)
            self._scan_segments = segments
            self._checkpoint_scan(final_time, len(segments))
            self.perf.set("frames_changed", changed_frames)

        self.tracker.update_stage(
            units_done=video.duration,
            video_time=video.duration,
            frame_index=offset_frames + scan_index,
            counters={"candidates": len(segments)},
        )
        self.tracker.end_stage("扫描完成")
        self._emit(force=True)
        self._log(
            f"扫描完成：解码 {scan_index + offset_frames} 帧，静态跳过 {scan_index - changed_frames} 帧，"
            f"生成候选 {len(segments)} 段，耗时 {scan_seconds:.1f} 秒"
        )
        return segments

    def _checkpoint_scan(self, scan_time: float, candidates: int) -> None:
        if self._cache is None:
            return
        self._cache.write_checkpoint(
            {
                "phase": "scan",
                "scan_time": round(max(0.0, scan_time), 3),
                "candidates": candidates,
                "updated": time.time(),
            }
        )

    # ------------------------------------------------------------------
    # OCR 阶段
    # ------------------------------------------------------------------
    def _ocr_phase(
        self, video: video_utils.VideoInfo, scan_segments: list[dict]
    ) -> tuple[list[dict], list[dict]]:
        assert self._cache is not None
        if not scan_segments:
            self.tracker.begin_stage(STAGE_OCR, units_total=1, video_total=video.duration, unit="段")
            self.tracker.end_stage("未检测到字幕区域变化")
            self._emit(force=True)
            return [], []

        cached = self._cache.read_ocr() if self.opt.use_cache else {}
        pending = [s for s in scan_segments if int(s.get("candidate", -1)) not in cached]
        cache_hits = len(scan_segments) - len(pending)
        self._log(
            f"OCR 阶段：候选 {len(scan_segments)} 段，缓存命中 {cache_hits} 段，待识别 {len(pending)} 段"
        )
        self.tracker.begin_stage(
            STAGE_OCR,
            units_total=len(scan_segments),
            frame_total=len(scan_segments),
            video_total=video.duration,
            detail="只识别变化帧，静态帧直接复用",
            unit="段",
        )
        self.tracker.update_stage(
            units_done=cache_hits,
            frame_index=cache_hits,
            counters={"cache_hits": cache_hits, "ocr_candidates": len(scan_segments)},
        )
        self._emit(force=True)

        ocr_result_map: dict[int, dict] = dict(cached)
        positions = {int(s["candidate"]): i + 1 for i, s in enumerate(scan_segments)}
        skip_blank = bool(self.ocr_cfg.get("skip_blank", True))
        done = cache_hits

        if pending:
            engine = None
            try:
                self.tracker.update_stage(detail="正在加载 OCR 模型…")
                self._emit(force=True)
                self._log("正在加载 OCR 引擎（首次启动约需数秒）…")
                init_start = time.perf_counter()
                with self.perf.stage("engine_init"):
                    engine = ocr_utils.create_engine(self.ocr_cfg)
                    engine.load()
                load_seconds = time.perf_counter() - init_start
                warm = engine.warmup()
                self.perf.add_stage("warmup", warm)
                self._log(f"OCR 引擎就绪：{engine.name}，初始化 {load_seconds:.1f} 秒")
            except Exception as exc:
                LOG.exception("OCR 引擎初始化失败")
                self._log(f"OCR 引擎初始化失败：{exc}")
                self.tracker.end_stage("OCR 引擎不可用")
                self._emit(force=True)
                raise RuntimeError(f"OCR 引擎初始化失败：{exc}") from exc

            pre_cfg = dict(self.cfg.get("preprocess") or {})
            conf_threshold = float(self.cfg.get("confidence_threshold", 0.62))
            retry = bool(self.ocr_cfg.get("retry_low_confidence", False))
            self.tracker.update_stage(detail="逐段识别字幕文本")
            self._emit(force=True)
            with self.perf.stage("ocr"):
                for seg in pending:
                    self._check_cancel()
                    cand = int(seg["candidate"])
                    crop_path = self._cache.crops_dir / str(seg.get("crop", ""))
                    frame_bgr = video_utils.read_image(crop_path)

                    record = self._new_record(seg)
                    if frame_bgr is None:
                        record["error"] = "crop missing"
                        ocr_result_map[cand] = record
                        self._cache.append_ocr(record)
                        self.perf.bump("ocr_failures")
                        done += 1
                        self._step_ocr(done, seg, positions, cache_hits, scan_segments, 0.0)
                        continue

                    prep_start = time.perf_counter()
                    prepared = preprocess_utils.preprocess_crop(frame_bgr, pre_cfg)
                    prepared_img = prepared.image if prepared is not None else frame_bgr
                    self.perf.add_stage("preprocess", time.perf_counter() - prep_start)

                    if skip_blank:
                        gray = prepared_img if prepared_img.ndim == 2 else prepared_img[:, :, 0]
                        if preprocess_utils.is_blank_frame(gray):
                            record["blank"] = True
                            record["elapsed_ms"] = 0.0
                            ocr_result_map[cand] = record
                            self._cache.append_ocr(record)
                            self.perf.bump("blank_skipped")
                            done += 1
                            self._step_ocr(done, seg, positions, cache_hits, scan_segments, 0.0)
                            continue

                    start = time.perf_counter()
                    result = engine.recognize(prepared_img)
                    elapsed = time.perf_counter() - start
                    self.perf.record_ocr(elapsed)

                    if retry and result.score < conf_threshold:
                        retry_cfg = dict(pre_cfg)
                        retry_cfg["binarize"] = True
                        retry_cfg["target_height"] = max(64, int(retry_cfg.get("target_height", 64)))
                        alt = preprocess_utils.preprocess_crop(frame_bgr, retry_cfg)
                        if alt is not None:
                            alt_result = engine.recognize(alt.image)
                            if alt_result.score > result.score:
                                result = alt_result
                                self._log(f"低置信度重试改善：{result.score:.2f}")

                    record.update(
                        {
                            "text": result.text,
                            "confidence": round(float(result.score), 4),
                            "lines": [
                                {"text": ln.text, "score": round(float(ln.score), 4)}
                                for ln in result.lines
                            ],
                            "elapsed_ms": round(elapsed * 1000, 1),
                            "error": result.error,
                        }
                    )
                    ocr_result_map[cand] = record
                    self._cache.append_ocr(record)
                    done += 1
                    if not result.text:
                        self.perf.bump("ocr_empty")
                    if result.error:
                        self.perf.bump("ocr_failures")
                    self._step_ocr(done, seg, positions, cache_hits, scan_segments, elapsed)
            try:
                engine.close()
            except Exception:
                pass

        self.tracker.update_stage(
            units_done=len(scan_segments),
            frame_index=len(scan_segments),
            counters={"cache_hits": cache_hits, "ocr_candidates": len(scan_segments)},
        )
        self.tracker.end_stage("OCR 完成")
        self._emit(force=True)

        records = [
            ocr_result_map[int(s["candidate"])]
            for s in scan_segments
            if int(s["candidate"]) in ocr_result_map
        ]
        self._raw_records = records
        if self._cache:
            self._cache.write_checkpoint(
                {
                    "phase": "ocr",
                    "scan_time": video.duration,
                    "candidates": len(scan_segments),
                    "updated": time.time(),
                }
            )
        self.perf.set("ocr_candidates", len(scan_segments))
        self.perf.set("cache_hits", cache_hits)
        self._log(
            f"OCR 完成：识别 {len(records)} 段，空白跳过 {int(self.perf.counter('blank_skipped'))} 段，"
            f"失败 {int(self.perf.counter('ocr_failures'))} 段"
        )
        return records, scan_segments

    def _new_record(self, seg: dict) -> dict:
        return {
            "candidate": int(seg["candidate"]),
            "region": int(seg.get("region", 0)),
            "frame_index": int(seg.get("frame_index", 0)),
            "time": float(seg.get("time", 0.0)),
            "segment_start": float(seg.get("start", 0.0)),
            "segment_end": float(seg.get("end", 0.0)),
            "text": "",
            "confidence": 0.0,
            "lines": [],
            "cached": False,
            "elapsed_ms": 0.0,
            "blank": False,
            "error": "",
        }

    def _step_ocr(
        self,
        done: int,
        seg: dict,
        positions: dict[int, int],
        cache_hits: int,
        scan_segments: list[dict],
        elapsed: float,
    ) -> None:
        cand = int(seg["candidate"])
        self.tracker.update_stage(
            units_done=done,
            video_time=float(seg.get("start", 0.0)),
            frame_index=positions.get(cand, done),
            frame_total=len(scan_segments),
            sample_seconds=elapsed,
            counters={
                "cache_hits": cache_hits,
                "ocr_done": done,
                "ocr_candidates": len(scan_segments),
                "blank_skipped": int(self.perf.counter("blank_skipped")),
            },
        )
        self._emit()

    # ------------------------------------------------------------------
    # 合并阶段
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 语音辅助：可用性判断 / 原始片段 / 转写 / 对齐
    # ------------------------------------------------------------------
    def _decide_asr(self, video: video_utils.VideoInfo) -> tuple[bool, str]:
        if not self.asr_cfg.get("enabled"):
            return False, "语音辅助未开启"
        if not video.has_audio:
            return False, "视频没有音轨"
        ok, reason = asr_utils.is_asr_available(self.asr_cfg)
        if not ok:
            return False, reason
        return True, ""

    def _build_raw_segments(self, scan_segments: list[dict], records=None) -> list[dict]:
        """把扫描候选与 OCR 结果合成「原始字幕片段」，供语音对齐与合并使用。"""
        if records is None:
            ocr_map = {int(r["candidate"]): r for r in self._raw_records}
        else:
            ocr_map = {int(key): value for key, value in records.items()}
        raw: list[dict] = []
        for seg in scan_segments:
            rec = ocr_map.get(int(seg.get("candidate", -1)))
            if rec is None:
                continue
            raw.append(
                {
                    "start": float(seg.get("start", 0.0)),
                    "end": float(seg.get("end", 0.0)),
                    "region": int(seg.get("region", 0)),
                    "text": rec.get("text", ""),
                    "confidence": float(rec.get("confidence", 0.0)),
                    "frame_index": int(seg.get("frame_index", 0)),
                    "image": str(seg.get("crop", "")),
                }
            )
        self.perf.set("segments_raw", len(raw))
        return raw

    def _asr_phase(self, video: video_utils.VideoInfo):
        """转写语音；任何失败都返回 None 并结束当前阶段，不影响 OCR 结果。"""
        cfg = self.asr_cfg
        picked = asr_utils.pick_model(str(cfg.get("model", "base") or "base"))
        if picked is None:
            self._finish_asr_skip("未安装语音模型")
            return None
        model_name, _model_path = picked
        requested = str(cfg.get("model", "base") or "base")
        if model_name != requested:
            self._log(f"语音模型 {requested} 未安装，回退到 {model_name}")
        language_setting = str(cfg.get("language", "auto") or "auto")
        cache = asr_utils.AsrCache(video.path)
        duration = max(0.1, video.duration)

        self._asr_meta.update(
            {
                "enabled": True,
                "skipped_reason": "",
                "model": model_name,
                "language": language_setting,
                "cached": False,
                "segments": 0,
            }
        )
        self.tracker.begin_stage(
            STAGE_ASR,
            units_total=duration,
            video_total=duration,
            detail="提取音频并本地识别",
            unit="秒",
            frame_text="准备中…",
        )
        self._emit(force=True)

        cached = asr_utils.load_cached_result(cache, model_name, language_setting)
        if cached is not None and cached.segments:
            self._asr_segments = [seg.to_dict() for seg in cached.segments]
            self._asr_meta.update(
                cached=True,
                segments=len(self._asr_segments),
                language=cached.language or language_setting,
                language_probability=cached.language_probability,
            )
            self.perf.bump("asr_cache_hits")
            self.perf.set("asr_segments", len(self._asr_segments))
            self.tracker.update_stage(
                units_done=duration,
                video_time=duration,
                frame_text=f"缓存命中：已识别 {len(self._asr_segments)} 段",
                detail="命中语音缓存，跳过转写",
                counters={"asr_segments": len(self._asr_segments), "asr_cached": 1},
            )
            self.tracker.end_stage(f"语音缓存命中：{len(self._asr_segments)} 段")
            self._emit(force=True)
            self._log(f"语音缓存命中：{len(self._asr_segments)} 段（模型 {model_name}，语言 {language_setting}）")
            return cached

        audio_path = None
        reason = ""
        self.tracker.update_stage(detail="正在提取音频（16kHz 单声道）…")
        self._emit(force=True)
        try:
            with self.perf.stage("audio_extract"):
                audio_path, reason = asr_utils.extract_audio(
                    video.path, cache, self.cancel_event, duration
                )
        except asr_utils.AsrCancelled:
            raise PipelineCancelled()
        except Exception as exc:
            LOG.exception("提取音频异常")
            reason = f"提取音频异常：{exc}"
        if audio_path is None:
            self._finish_asr_skip(reason or "提取音频失败")
            return None

        engine = asr_utils.AsrEngine(cfg)
        ok, reason = engine.available()
        if not ok:
            self._finish_asr_skip(reason)
            return None

        self.tracker.update_stage(detail=f"正在加载语音模型 {model_name}…")
        self._emit(force=True)
        self._log(f"正在加载语音模型 {model_name}…")
        state = {"last": time.perf_counter(), "fraction": 0.0}

        def on_progress(fraction: float, count: int, segment) -> None:
            now = time.perf_counter()
            delta = max(0.0, fraction - state["fraction"])
            self.tracker.update_stage(
                units_done=min(duration, fraction * duration),
                video_time=min(duration, fraction * duration),
                frame_text=f"已识别 {count} 段",
                detail=f"语音识别 · 已识别 {count} 段",
                sample_seconds=max(0.0, now - state["last"]),
                sample_units=max(0.1, delta * duration),
                counters={"asr_segments": count},
            )
            state["last"] = now
            state["fraction"] = max(state["fraction"], fraction)
            self._emit()

        try:
            self.tracker.update_stage(detail="语音识别中…")
            result = engine.transcribe(
                audio_path,
                on_progress=on_progress,
                cancel_event=self.cancel_event,
                language_override=language_setting,
            )
        except Exception as exc:
            LOG.exception("语音识别异常")
            self._finish_asr_skip(f"语音识别异常：{exc}")
            return None

        self.perf.add_stage("asr", result.elapsed)
        self.perf.set("asr_seconds", round(result.elapsed, 2))
        if result.cancelled:
            self._asr_segments = [seg.to_dict() for seg in result.segments]
            self._asr_meta.update(
                segments=len(self._asr_segments),
                language=result.language or language_setting,
                skipped_reason="用户取消",
            )
            self.tracker.end_stage("语音识别已取消（保留已完成部分）")
            self._emit(force=True)
            raise PipelineCancelled()
        if result.skipped_reason:
            self._finish_asr_skip(result.skipped_reason)
            return None
        if not result.segments:
            self._finish_asr_skip("未识别到语音内容")
            return None

        self._asr_segments = [seg.to_dict() for seg in result.segments]
        self._asr_meta.update(
            cached=False,
            segments=len(self._asr_segments),
            language=result.language or language_setting,
            language_probability=result.language_probability,
            model=result.model or model_name,
        )
        self.perf.set("asr_segments", len(self._asr_segments))
        self.perf.bump("asr_runs")
        self.tracker.update_stage(
            units_done=duration,
            video_time=duration,
            frame_text=f"已识别 {len(self._asr_segments)} 段",
            counters={"asr_segments": len(self._asr_segments)},
        )
        self.tracker.end_stage(f"语音识别完成：{len(self._asr_segments)} 段")
        self._emit(force=True)
        self._log(
            f"语音识别完成：{len(self._asr_segments)} 段，语言 {result.language or '未知'}，"
            f"用时 {result.elapsed:.1f} 秒"
        )
        asr_utils.save_result(cache, model_name, language_setting, result)
        return result

    def _finish_asr_skip(self, reason: str) -> None:
        self._asr_meta.update({"enabled": True, "skipped_reason": reason, "segments": 0})
        self.perf.bump("asr_skipped")
        try:
            self.tracker.end_stage(f"语音辅助已跳过：{reason}")
        except Exception:
            pass
        self._emit(force=True)
        self._log(f"语音辅助已跳过：{reason}（OCR 结果不受影响）")

    def _align_phase(self, raw_segments: list[dict], result) -> None:
        cfg = self.asr_cfg
        self.tracker.begin_stage(
            STAGE_ALIGN,
            units_total=max(1, len(raw_segments)),
            detail="按时间轴与文本相似度对齐语音",
            unit="条",
        )
        self._emit(force=True)
        asr_dicts = [seg.to_dict() for seg in result.segments]
        stats = align_utils.align_segments(
            raw_segments,
            asr_dicts,
            align_window=float(cfg.get("align_window", 1.2) or 1.2),
            align_threshold=float(cfg.get("align_threshold", 0.45) or 0.45),
        )
        model_name = self._asr_meta.get("model", "")
        language = self._asr_meta.get("language", "")
        for seg in raw_segments:
            seg["asr_model"] = model_name
            seg["asr_language"] = language
        self.tracker.update_stage(units_done=len(raw_segments))
        self.tracker.end_stage(f"对齐完成：{stats.filled} / {len(raw_segments)} 条有语音参考")
        self._emit(force=True)
        self._asr_stats = stats.to_dict()
        self._asr_meta["align"] = stats.to_dict()
        self.perf.set("asr_aligned", stats.filled)
        self.perf.set("asr_similarity_avg", round(stats.similarity_avg, 3))
        self.perf.set("asr_low_conf_covered", stats.low_conf_covered)
        self._log(
            f"语音对齐完成：{stats.filled} 条有参考，重叠 {stats.overlap} 条，"
            f"邻近 {stats.nearest} 条，低置信覆盖 {stats.low_conf_covered} 条"
        )

    def _apply_asr_meta(self, segments: list[dict]) -> None:
        enabled = bool(self._asr_meta.get("enabled")) and not self._asr_meta.get("skipped_reason")
        model_name = str(self._asr_meta.get("model", ""))
        language = str(self._asr_meta.get("language", ""))
        for seg in segments:
            seg["asr_enabled"] = enabled
            seg.setdefault("asr_text", "")
            seg.setdefault("asr_score", 0.0)
            seg.setdefault("asr_similarity", 0.0)
            seg.setdefault("asr_match", False)
            seg.setdefault("asr_adopted", False)
            if enabled:
                seg["asr_model"] = model_name
                seg["asr_language"] = language
        self.perf.set("asr_reference_rows", sum(1 for s in segments if s.get("asr_text")))

    # ------------------------------------------------------------------
    # 合并阶段
    # ------------------------------------------------------------------
    def _merge_phase(self, raw: list[dict]) -> list[dict]:
        self.tracker.begin_stage(
            STAGE_MERGE,
            units_total=max(1, len(raw)),
            detail="相似文本合并去重",
            unit="条",
        )
        self._emit(force=True)
        with self.perf.stage("merge"):
            merged = dedupe_utils.merge_segments(
                raw,
                similarity_threshold=float(self.cfg.get("similarity_threshold", 0.82)),
                merge_window=float(self.cfg.get("merge_window", 0.40)),
                min_text_length=int(self.cfg.get("min_text_length", 1)),
                confidence_threshold=float(self.cfg.get("confidence_threshold", 0.62)),
                asr_align_threshold=float(self.asr_cfg.get("align_threshold", 0.45) or 0.45),
            )
        self.tracker.update_stage(units_done=len(raw))
        self.tracker.end_stage(f"合并完成：{len(raw)} → {len(merged)} 条")
        self._emit(force=True)
        self.perf.set("segments_final", len(merged))
        self.perf.set("low_confidence", sum(1 for s in merged if s.get("low_confidence")))
        self._log(f"去重合并完成：{len(raw)} 条 OCR 片段 → {len(merged)} 条字幕")
        return merged

    # ------------------------------------------------------------------
    # 缓存结果
    # ------------------------------------------------------------------
    def _load_cached_result(self, video: video_utils.VideoInfo) -> PipelineResult | None:
        assert self._cache is not None
        data = self._cache.read_result()
        segments = data.get("segments") or []
        if not data.get("complete"):
            return None
        self._log(f"命中完整缓存，直接载入 {len(segments)} 条字幕")
        self.tracker.begin_stage(STAGE_SCAN, units_total=video.duration, video_total=video.duration)
        self.tracker.update_stage(units_done=video.duration, video_time=video.duration)
        self.tracker.end_stage("缓存")
        self.tracker.begin_stage(STAGE_OCR, units_total=max(1, len(segments)), unit="段")
        self.tracker.update_stage(units_done=len(segments))
        self.tracker.end_stage("缓存")
        self.tracker.begin_stage(STAGE_MERGE, units_total=max(1, len(segments)), unit="条")
        self.tracker.update_stage(units_done=len(segments))
        self.tracker.finish()
        self._emit(force=True)
        self.perf.set_meta(video=video.path)
        self.perf.mark_finished()
        report = data.get("perf") or self.perf.report(video.duration, len(self.opt.regions))
        asr_data = data.get("asr") or {}
        self._asr_segments = list(asr_data.get("segments") or [])
        self._asr_meta = dict(asr_data.get("meta") or {"enabled": False, "skipped_reason": ""})
        return PipelineResult(
            video=video,
            segments=segments,
            raw_records=data.get("raw") or [],
            perf=report,
            cancelled=False,
            from_cache=True,
            cache_key=self._cache.key,
            cache_hit_ocr=len(segments),
            asr_segments=list(self._asr_segments),
            asr_meta=dict(self._asr_meta),
            stats={"from_cache": True},
        )


@dataclass
class _RegionState:
    region: int
    quality: int = 92
    periodic_interval: float = 0.9
    prev_small: np.ndarray | None = None
    seg_start: float = 0.0
    best_jpeg: bytes | None = None
    best_sharp: float = 0.0
    best_frame: int = 0
    last_diff: float = 0.0
    start_frame: int = 0
    mode: str = "diff"           # diff = 变化检测；periodic = 背景过乱时的定时采样
    periodic_prev_t: float = 0.0
    short_runs: int = 0

    def start_run(self, t: float, crop: np.ndarray, small: np.ndarray, frame_index: int) -> None:
        self.seg_start = float(t)
        self.start_frame = int(frame_index)
        self.best_frame = int(frame_index)
        self.best_sharp = max(0.0, preprocess_utils.estimate_sharpness(small))
        try:
            self.best_jpeg = video_utils.encode_jpeg(crop, self.quality)
        except Exception:
            self.best_jpeg = None

    def update_best(self, crop: np.ndarray, sharp: float, frame_index: int) -> None:
        try:
            self.best_jpeg = video_utils.encode_jpeg(crop, self.quality)
            self.best_sharp = float(sharp)
            self.best_frame = int(frame_index)
        except Exception:
            pass

    def reset_run(self) -> None:
        self.prev_small = None
        self.best_jpeg = None
        self.best_sharp = 0.0
        self.seg_start = 0.0


# ---------------------------------------------------------------------------
# 导出任务（带进度与预计剩余时间）
# ---------------------------------------------------------------------------
EXPORT_FORMATS = {
    "csv": ("CSV 表格", "csv", export_utils.export_csv),
    "xlsx": ("Excel 工作簿", "xlsx", export_utils.export_xlsx),
    "srt": ("SRT 字幕", "srt", export_utils.export_srt),
    "txt": ("TXT 文本", "txt", export_utils.export_txt),
}


def export_rows(
    rows: list[dict],
    formats: list[str],
    out_dir: str | Path,
    base_name: str,
    on_progress: Callable[[ProgressState], None] | None = None,
    on_log: Callable[[str], None] | None = None,
    cancel_event=None,
) -> dict[str, Any]:
    """导出多个格式，进度按「格式数 × 行数」推进，并给出 ETA。"""
    formats = [f for f in formats if f in EXPORT_FORMATS]
    if not formats:
        raise ValueError("没有选择导出格式")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tracker = ProgressTracker([STAGE_EXPORT], {STAGE_EXPORT: 1.0}, eta_min_samples=3)
    row_total = max(1, len(rows))
    total_units = max(1, len(formats) * row_total)
    tracker.begin_stage(
        STAGE_EXPORT,
        units_total=total_units,
        frame_total=row_total,
        video_total=0.0,
        detail="写入文件",
        unit="行",
    )
    throttle = UpdateThrottle(0.1)
    finished: list[str] = []
    started = time.perf_counter()
    state = {"last_units": 0.0, "chunk_start": time.perf_counter()}

    def emit(force: bool = False) -> None:
        if on_progress and (force or throttle.ready()):
            try:
                on_progress(tracker.snapshot())
            except Exception:
                LOG.exception("导出进度回调异常")

    def progress_cb(fraction: float, detail: str, base: float) -> None:
        units = base + fraction * row_total
        now = time.perf_counter()
        new_units = max(0.0, units - state["last_units"])
        tracker.update_stage(
            units_done=units,
            frame_index=int(min(row_total, fraction * row_total)),
            detail=detail,
            sample_seconds=max(0.0, now - state["chunk_start"]),
            sample_units=max(1.0, new_units),
        )
        state["last_units"] = max(state["last_units"], units)
        state["chunk_start"] = now
        emit()

    try:
        for fmt_index, fmt in enumerate(formats):
            if cancel_event is not None and cancel_event.is_set():
                raise PipelineCancelled()
            label, suffix, func = EXPORT_FORMATS[fmt]
            path = out_dir / f"{base_name}.{suffix}"
            base_done = float(fmt_index * row_total)
            state["chunk_start"] = time.perf_counter()
            func(path, rows, progress=lambda f, d, _b=base_done: progress_cb(f, d, _b))
            finished.append(str(path))
            if on_log:
                on_log(f"已导出 {label}：{path.name}")
            tracker.update_stage(units_done=(fmt_index + 1) * row_total, detail=f"{label} 完成")
            state["last_units"] = float((fmt_index + 1) * row_total)
            emit(force=True)
        tracker.end_stage("导出完成")
        tracker.finish()
        emit(force=True)
        return {
            "files": finished,
            "seconds": round(time.perf_counter() - started, 2),
            "rows": len(rows),
        }
    except PipelineCancelled:
        tracker.cancel()
        emit(force=True)
        return {"files": finished, "seconds": round(time.perf_counter() - started, 2), "cancelled": True}

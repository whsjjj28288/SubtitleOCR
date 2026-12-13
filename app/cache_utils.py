"""任务缓存：抽帧候选、OCR 结果、断点、最终结果。

目录结构（%LOCALAPPDATA%\\SubtitleOCR\\cache\\<key>）::

    meta.json          参数与视频指纹
    scan.jsonl         扫描阶段产出的候选段落
    crops/*.jpg        候选字幕裁剪图（仅变化帧，用于 OCR 与人工核对）
    ocr.jsonl          OCR 结果（逐条追加，可断点续跑）
    checkpoint.json    扫描断点
    result.json        合并后的最终结果
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from .paths import PIPELINE_VERSION, cache_root

LOG = logging.getLogger(__name__)

CACHE_VERSION = 3


def _hash_key(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _read_json(path: Path, default=None):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        LOG.exception("读取缓存失败: %s", path)
    return default


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        LOG.exception("写入缓存失败: %s", path)
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


@dataclass
class CacheStatus:
    state: str          # none / partial / complete
    segments: int = 0
    ocr_done: int = 0
    candidates: int = 0
    size_mb: float = 0.0
    updated: float = 0.0
    key: str = ""

    @property
    def label(self) -> str:
        return {
            "none": "无缓存",
            "partial": "断点缓存",
            "complete": "已缓存",
        }.get(self.state, self.state)


class TaskCache:
    """单个视频 + 区域 + 参数组合的缓存。"""

    def __init__(self, video_path: str, regions: list[dict], params: dict, enabled: bool = True) -> None:
        self.video_path = video_path
        self.regions = regions
        self.params = params
        self.enabled = enabled
        stat = Path(video_path).stat() if Path(video_path).exists() else None
        self.identity = {
            "path": os.path.normcase(os.path.abspath(video_path)),
            "size": stat.st_size if stat else 0,
            "mtime": int(stat.st_mtime) if stat else 0,
            "regions": regions,
            "params": params,
            "pipeline": PIPELINE_VERSION,
            "cache": CACHE_VERSION,
        }
        self.key = _hash_key(self.identity)
        self.root = cache_root() / self.key
        self.crops_dir = self.root / "crops"
        self.meta_path = self.root / "meta.json"
        self.scan_path = self.root / "scan.jsonl"
        self.ocr_path = self.root / "ocr.jsonl"
        self.checkpoint_path = self.root / "checkpoint.json"
        self.result_path = self.root / "result.json"

    # -- 生命周期 -----------------------------------------------------------
    def prepare(self, clean: bool = False) -> None:
        if clean and self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.crops_dir.mkdir(parents=True, exist_ok=True)
        if self.enabled and not self.meta_path.exists():
            _write_json(
                self.meta_path,
                {
                    "created": time.time(),
                    "identity": self.identity,
                    "app": PIPELINE_VERSION,
                },
            )

    def clear(self) -> None:
        try:
            if self.root.exists():
                shutil.rmtree(self.root, ignore_errors=True)
        except Exception:
            LOG.exception("清理缓存失败: %s", self.root)

    # -- 状态 ---------------------------------------------------------------
    def size_bytes(self) -> int:
        if not self.root.exists():
            return 0
        total = 0
        for path in self.root.rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
        return total

    def status(self) -> CacheStatus:
        if not self.root.exists():
            return CacheStatus("none", key=self.key)
        state = "partial"
        segments = 0
        ocr_done = 0
        candidates = 0
        result = _read_json(self.result_path)
        checkpoint = _read_json(self.checkpoint_path)
        if result and result.get("complete"):
            state = "complete"
            segments = len(result.get("segments") or [])
        if self.scan_path.exists():
            candidates = sum(1 for _ in _iter_jsonl(self.scan_path))
        if self.ocr_path.exists():
            ocr_done = sum(1 for _ in _iter_jsonl(self.ocr_path))
        if not candidates and checkpoint:
            candidates = int(checkpoint.get("candidates", 0))
        if state != "complete" and not candidates and not ocr_done and not checkpoint:
            state = "none"
        return CacheStatus(
            state=state,
            segments=segments,
            ocr_done=ocr_done,
            candidates=candidates,
            size_mb=round(self.size_bytes() / (1024 * 1024), 1),
            updated=self.root.stat().st_mtime if self.root.exists() else 0.0,
            key=self.key,
        )

    # -- 扫描 ---------------------------------------------------------------
    def append_scan(self, record: dict) -> None:
        if not self.enabled:
            return
        self._append_jsonl(self.scan_path, record)

    def read_scan(self) -> list[dict]:
        return list(_iter_jsonl(self.scan_path))

    def reset_scan(self) -> None:
        try:
            self.scan_path.unlink(missing_ok=True)
            self.checkpoint_path.unlink(missing_ok=True)
            if self.crops_dir.exists():
                shutil.rmtree(self.crops_dir, ignore_errors=True)
            self.crops_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            LOG.exception("重置扫描缓存失败")

    def crop_path(self, candidate: int, region: int) -> Path:
        return self.crops_dir / f"{candidate:06d}_r{region}.jpg"

    def write_crop(self, path: Path, data: bytes) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except Exception:
            LOG.exception("写入裁剪图失败: %s", path)

    # -- 断点 ---------------------------------------------------------------
    def write_checkpoint(self, data: dict) -> None:
        if not self.enabled:
            return
        _write_json(self.checkpoint_path, data)

    def read_checkpoint(self) -> dict:
        return _read_json(self.checkpoint_path, {}) or {}

    def clear_checkpoint(self) -> None:
        try:
            self.checkpoint_path.unlink(missing_ok=True)
        except Exception:
            pass

    # -- OCR ----------------------------------------------------------------
    def append_ocr(self, record: dict) -> None:
        if not self.enabled:
            return
        self._append_jsonl(self.ocr_path, record)

    def read_ocr(self) -> dict[int, dict]:
        result: dict[int, dict] = {}
        for record in _iter_jsonl(self.ocr_path):
            try:
                result[int(record["candidate"])] = record
            except Exception:
                continue
        return result

    def reset_ocr(self) -> None:
        try:
            self.ocr_path.unlink(missing_ok=True)
        except Exception:
            pass

    # -- 结果 ---------------------------------------------------------------
    def write_result(self, data: dict) -> None:
        if not self.enabled:
            return
        _write_json(self.result_path, data)

    def read_result(self) -> dict:
        return _read_json(self.result_path, {}) or {}

    def _append_jsonl(self, path: Path, record: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            LOG.exception("追加缓存记录失败: %s", path)


def _iter_jsonl(path: Path):
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except Exception:
                    continue
    except Exception:
        LOG.exception("读取缓存行失败: %s", path)


def prune_caches(max_gb: float = 4.0, keep_days: int = 30) -> tuple[int, float]:
    """按 LRU 清理缓存，返回 (删除数量, 释放 MB)。"""
    root = cache_root()
    if not root.exists():
        return (0, 0.0)
    entries: list[tuple[float, int, Path]] = []
    now = time.time()
    for child in root.iterdir():
        if not child.is_dir():
            continue
        try:
            size = sum(p.stat().st_size for p in child.rglob("*") if p.is_file())
            mtime = child.stat().st_mtime
        except OSError:
            continue
        entries.append((mtime, size, child))
    entries.sort(key=lambda item: item[0])
    total = sum(size for _m, size, _p in entries)
    limit = max(0.2, float(max_gb)) * 1024 ** 3
    removed = 0
    freed = 0
    for mtime, size, path in entries:
        expired = keep_days > 0 and (now - mtime) > keep_days * 86400
        if total <= limit and not expired:
            continue
        shutil.rmtree(path, ignore_errors=True)
        total -= size
        freed += size
        removed += 1
    return (removed, round(freed / (1024 * 1024), 1))


def cache_overview() -> dict:
    root = cache_root()
    total = 0
    count = 0
    if root.exists():
        for child in root.iterdir():
            if child.is_dir():
                count += 1
                try:
                    total += sum(p.stat().st_size for p in child.rglob("*") if p.is_file())
                except OSError:
                    pass
    return {"count": count, "size_mb": round(total / (1024 * 1024), 1), "root": str(root)}

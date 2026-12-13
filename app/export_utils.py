"""导出 CSV / Excel / TXT / SRT。

* 全部采用流式/分批写入，避免一次性构造超大 DataFrame 或列表；
* 导出过程提供进度回调，UI 可显示「导出阶段 + 预计剩余」；
* CSV 默认 UTF-8 BOM，Excel 直接打开中文不乱码。
"""
from __future__ import annotations

import csv
import logging
import os
from pathlib import Path
from typing import Callable, Iterable

from .progress_utils import format_video_clock

LOG = logging.getLogger(__name__)

ProgressCb = Callable[[float, str], None]

EXPORT_FIELDS = [
    ("index", "序号"),
    ("start", "开始时间"),
    ("end", "结束时间"),
    ("duration", "时长(秒)"),
    ("text", "字幕文本"),
    ("confidence", "置信度"),
    ("region", "区域编号"),
    ("frame_index", "帧号"),
    ("low_confidence", "低置信度"),
    ("edited", "人工修改"),
    ("fragments", "原始OCR片段"),
    ("asr_text", "语音参考文本"),
    ("asr_score", "语音置信度"),
    ("asr_similarity", "语音文本相似度"),
    ("asr_model", "语音模型档位"),
    ("asr_language", "语音语言"),
    ("asr_enabled", "是否启用语音辅助"),
    ("asr_adopted", "是否采用语音参考"),
]


def _format_timecode(seconds: float, sep: str = ",") -> str:
    seconds = max(0.0, float(seconds))
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def _row_values(row: dict) -> list:
    values = []
    for key, _label in EXPORT_FIELDS:
        value = row.get(key, "")
        if key in ("low_confidence", "edited", "asr_enabled", "asr_adopted"):
            value = "是" if value else "否"
        elif key == "start":
            value = format_video_clock(value)
        elif key == "end":
            value = format_video_clock(value)
        elif key in ("confidence", "asr_score", "asr_similarity"):
            value = round(float(value or 0.0), 4)
        elif key == "fragments" and isinstance(value, (list, tuple)):
            value = " | ".join(str(v) for v in value)
        elif value is None:
            value = ""
        values.append(value)
    return values


def _notify(cb: ProgressCb | None, fraction: float, detail: str) -> None:
    if cb:
        try:
            cb(max(0.0, min(1.0, fraction)), detail)
        except Exception:
            LOG.exception("导出进度回调异常")


def export_csv(
    path: str | Path,
    rows: list[dict],
    progress: ProgressCb | None = None,
    bom: bool = True,
    batch_size: int = 500,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if bom else "utf-8"
    total = max(1, len(rows))
    with path.open("w", encoding=encoding, newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for _key, label in EXPORT_FIELDS])
        for idx, row in enumerate(rows, start=1):
            writer.writerow(_row_values(row))
            if idx % batch_size == 0:
                _notify(progress, idx / total, f"已写入 {idx} / {total} 行")
    _notify(progress, 1.0, "CSV 导出完成")
    return path


def export_txt(
    path: str | Path,
    rows: list[dict],
    progress: ProgressCb | None = None,
    batch_size: int = 500,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, len(rows))
    with path.open("w", encoding="utf-8-sig") as fh:
        for idx, row in enumerate(rows, start=1):
            fh.write(
                f"[{format_video_clock(row['start'])} --> {format_video_clock(row['end'])}] "
                f"{row.get('text', '')}\n"
            )
            if idx % batch_size == 0:
                _notify(progress, idx / total, f"已写入 {idx} / {total} 行")
    _notify(progress, 1.0, "TXT 导出完成")
    return path


def export_srt(
    path: str | Path,
    rows: list[dict],
    progress: ProgressCb | None = None,
    batch_size: int = 500,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, len(rows))
    with path.open("w", encoding="utf-8-sig", newline="\n") as fh:
        for idx, row in enumerate(rows, start=1):
            start = _format_timecode(row["start"], ",")
            end = _format_timecode(row["end"], ",")
            text = str(row.get("text", "")).strip() or " "
            fh.write(f"{idx}\n{start} --> {end}\n{text}\n\n")
            if idx % batch_size == 0:
                _notify(progress, idx / total, f"已写入 {idx} / {total} 条字幕")
    _notify(progress, 1.0, "SRT 导出完成")
    return path


def export_xlsx(
    path: str | Path,
    rows: list[dict],
    progress: ProgressCb | None = None,
    batch_size: int = 300,
) -> Path:
    """用 write_only 模式分批写入，内存占用与行数基本无关。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, len(rows))
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("字幕")

    widths = [7, 12, 12, 11, 62, 9, 9, 9, 11, 11, 46, 46, 10, 10, 10, 9, 9, 10]
    for i, width in enumerate(widths, start=1):
        try:
            ws.column_dimensions[get_column_letter(i)].width = width
        except Exception:
            pass

    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill("solid", fgColor="2B3A55")
    align = Alignment(horizontal="left", vertical="center", wrap_text=False)
    center = Alignment(horizontal="center", vertical="center")

    from openpyxl.cell import WriteOnlyCell

    cells = []
    for label in [label for _key, label in EXPORT_FIELDS]:
        cell = WriteOnlyCell(ws, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center
        cells.append(cell)
    ws.append(cells)

    for idx, row in enumerate(rows, start=1):
        values = _row_values(row)
        line = []
        for col, value in enumerate(values):
            cell = WriteOnlyCell(ws, value=value)
            cell.alignment = align if col in (4, 10) else center
            low = bool(row.get("low_confidence"))
            if low and col in (4, 5):
                cell.font = Font(color="B45309")
            line.append(cell)
        ws.append(line)
        if idx % batch_size == 0:
            _notify(progress, idx / total, f"已写入 {idx} / {total} 行")

    tmp = path.with_suffix(".xlsx.tmp")
    wb.save(tmp)
    os.replace(tmp, path)
    _notify(progress, 1.0, "Excel 导出完成")
    return path


def export_raw_csv(path: str | Path, raw_records: Iterable[dict], progress: ProgressCb | None = None) -> Path:
    """导出原始 OCR 记录（不做合并），便于回溯。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    records = list(raw_records)
    fields = [
        ("candidate", "候选序号"),
        ("region", "区域编号"),
        ("frame_index", "帧号"),
        ("time", "时间点(秒)"),
        ("segment_start", "段落开始"),
        ("segment_end", "段落结束"),
        ("text", "OCR文本"),
        ("confidence", "置信度"),
        ("cached", "缓存命中"),
        ("elapsed_ms", "耗时(ms)"),
    ]
    total = max(1, len(records))
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([label for _k, label in fields])
        for idx, rec in enumerate(records, start=1):
            writer.writerow(
                [
                    rec.get("candidate", ""),
                    int(rec.get("region", 0)) + 1,
                    rec.get("frame_index", ""),
                    round(float(rec.get("time", 0.0)), 3),
                    round(float(rec.get("segment_start", 0.0)), 3),
                    round(float(rec.get("segment_end", 0.0)), 3),
                    rec.get("text", ""),
                    round(float(rec.get("confidence", 0.0)), 4),
                    "是" if rec.get("cached") else "否",
                    round(float(rec.get("elapsed_ms", 0.0)), 1),
                ]
            )
            if idx % 500 == 0:
                _notify(progress, idx / total, f"已写入 {idx} / {total} 条原始记录")
    _notify(progress, 1.0, "原始结果导出完成")
    return path


def default_export_dir() -> Path:
    from .paths import data_root

    path = data_root() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def suggested_name(video_path: str, suffix: str) -> str:
    stem = Path(video_path).stem if video_path else "字幕"
    stem = "".join(ch for ch in stem if ch not in '\\/:*?"<>|').strip() or "字幕"
    return f"{stem}_字幕.{suffix}"

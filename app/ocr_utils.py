"""OCR 引擎封装（PaddleOCR 优先，RapidOCR 作为可选兜底）。

* 模型全部从 `models/` 离线加载，不联网、不上传任何画面；
* CPU 线程数、mkldnn、方向分类、检测尺寸、识别批大小均可配置；
* 引擎初始化失败时抛出 OcrUnavailable，UI 给出可读的错误提示而不是崩溃。
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .paths import app_root, models_dir, resource_path

LOG = logging.getLogger(__name__)


class OcrUnavailable(RuntimeError):
    pass


@dataclass
class OcrLine:
    text: str
    score: float
    box: list[list[float]] = field(default_factory=list)

    @property
    def y_center(self) -> float:
        if not self.box:
            return 0.0
        return sum(pt[1] for pt in self.box) / len(self.box)

    @property
    def x_center(self) -> float:
        if not self.box:
            return 0.0
        return sum(pt[0] for pt in self.box) / len(self.box)

    @property
    def height(self) -> float:
        if not self.box:
            return 0.0
        ys = [pt[1] for pt in self.box]
        return max(ys) - min(ys)


@dataclass
class OcrResult:
    text: str
    score: float
    lines: list[OcrLine] = field(default_factory=list)
    engine: str = ""
    elapsed_ms: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.text) and not self.error


def _join_lines(lines: list[OcrLine]) -> str:
    """把多行检测结果拼成文本：同一视觉行用空格，换行用 \\n。"""
    if not lines:
        return ""
    ordered = sorted(lines, key=lambda ln: (ln.y_center, ln.x_center))
    rows: list[list[OcrLine]] = []
    for line in ordered:
        placed = False
        for row in rows:
            ref = row[0]
            height = max(1.0, min(ref.height, line.height) if ref.height and line.height else 1.0)
            if abs(line.y_center - ref.y_center) <= height * 0.55:
                row.append(line)
                placed = True
                break
        if not placed:
            rows.append([line])
    parts: list[str] = []
    for row in rows:
        row.sort(key=lambda ln: ln.x_center)
        parts.append("".join(ln.text for ln in row if ln.text))
    text = "\n".join(p for p in parts if p).strip()
    return text


def _parse_paddle_result(raw) -> tuple[list[OcrLine], str]:
    """兼容 PaddleOCR 2.x 的多种返回结构。"""
    lines: list[OcrLine] = []
    error = ""
    if raw is None:
        return lines, "OCR 返回空结果"
    data = raw
    # 单图: [ [box, (text, score)], ... ] ；多图: [ [ ... ] ]
    if isinstance(data, (list, tuple)) and len(data) > 0:
        first = data[0]
        if isinstance(first, (list, tuple)) and first and isinstance(first[0], (list, tuple)) and len(first[0]) == 4:
            try:
                if all(isinstance(p, (list, tuple)) and len(p) == 2 for p in first):
                    data = [data]
            except Exception:
                pass
    if isinstance(data, dict):  # 新版返回
        texts = data.get("rec_texts") or []
        scores = data.get("rec_scores") or []
        boxes = data.get("rec_polys") or data.get("dt_polys") or []
        for text, score, box in zip(texts, scores, boxes):
            lines.append(OcrLine(str(text), float(score), _box_to_list(box)))
        return lines, ""
    if isinstance(data, (list, tuple)) and data:
        page = data[0] if isinstance(data[0], (list, tuple)) and data[0] and isinstance(
            data[0][0], (list, tuple, dict)) else data
        if page is None:
            return lines, ""
        for item in page:
            try:
                if isinstance(item, dict):
                    lines.append(
                        OcrLine(str(item.get("text", "")), float(item.get("score", 0.0)),
                                _box_to_list(item.get("box") or item.get("points") or []))
                    )
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    box, payload = item[0], item[1]
                    if isinstance(payload, (list, tuple)) and len(payload) >= 2:
                        text, score = payload[0], payload[1]
                    elif isinstance(payload, dict):
                        text, score = payload.get("text", ""), payload.get("score", 0.0)
                    else:
                        continue
                    lines.append(OcrLine(str(text), float(score), _box_to_list(box)))
            except Exception:
                LOG.exception("解析 OCR 行失败: %r", item)
                error = "解析 OCR 结果失败"
    return lines, error


def _box_to_list(box) -> list[list[float]]:
    try:
        if box is None:
            return []
        arr = np.asarray(box, dtype=float)
        if arr.ndim == 2 and arr.shape[1] >= 2:
            return [[float(x), float(y)] for x, y in arr[:, :2]]
        if arr.ndim == 1 and arr.size >= 4:
            x1, y1, x2, y2 = arr[:4]
            return [[float(x1), float(y1)], [float(x2), float(y1)], [float(x2), float(y2)], [float(x1), float(y2)]]
    except Exception:
        pass
    return []


def _is_ascii(text: str) -> bool:
    try:
        str(text).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False


class BaseOcrEngine:
    name = "base"
    version = "0"

    def available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def load(self) -> None:
        raise NotImplementedError

    def recognize(self, image: np.ndarray) -> OcrResult:
        raise NotImplementedError

    def close(self) -> None:
        pass


class PaddleOcrEngine(BaseOcrEngine):
    name = "paddle"
    version = "ppocr-v4-mobile"

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self._engine = None
        self._load_error = ""
        self.model_paths = {
            "det": models_dir() / "det",
            "rec": models_dir() / "rec",
            "cls": models_dir() / "cls",
        }
        self.lang = cfg.get("lang", "ch")
        self.use_angle_cls = bool(cfg.get("use_angle_cls", False))
        self.cpu_threads = int(cfg.get("cpu_threads", 0) or 0)
        self.rec_batch_num = max(1, int(cfg.get("rec_batch_num", 6)))
        self.det_limit_side_len = int(cfg.get("det_limit_side_len", 960))
        self.det_limit_type = str(cfg.get("det_limit_type", "max"))
        self.enable_mkldnn = bool(cfg.get("enable_mkldnn", True))
        self.drop_score = float(cfg.get("drop_score", 0.45))

    def available(self) -> tuple[bool, str]:
        try:
            import paddleocr  # noqa: F401
        except Exception as exc:  # pragma: no cover - 环境相关
            return False, f"PaddleOCR 不可用：{exc}"
        missing = [k for k, p in self.model_paths.items() if k in ("det", "rec") and not p.exists()]
        if missing:
            return False, f"缺少离线模型目录：{', '.join(missing)}"
        return True, ""

    def _configure_env(self) -> None:
        threads = self.cpu_threads or max(1, (os.cpu_count() or 4) // 2)
        for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
            os.environ.setdefault(key, str(threads))
        if self.enable_mkldnn:
            os.environ.setdefault("FLAGS_use_mkldnn", "1")
            os.environ.setdefault("FLAGS_use_mkldnn_paddle", "1")
        os.environ.setdefault("GLOG_minloglevel", "2")
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    def load(self) -> None:
        if self._engine is not None:
            return
        ok, reason = self.available()
        if not ok:
            raise OcrUnavailable(reason)
        self._configure_env()
        import paddle  # noqa: F401
        from paddleocr import PaddleOCR

        threads = self.cpu_threads or max(1, (os.cpu_count() or 4) // 2)

        # Paddle Inference 在 Windows 上用窄字符文件流打开模型，遇到中文路径会失败。
        # 解决方式：把模型目录换成「相对路径」——字符串全 ASCII，由系统按当前目录解析，
        # 即使当前目录本身含中文也没有问题。必要时临时切换工作目录到程序根目录。
        model_dirs = {name: str(path) for name, path in self.model_paths.items()}
        old_cwd: str | None = None
        if not all(_is_ascii(value) for value in model_dirs.values()):
            rel_dirs = {}
            cwd = os.getcwd()
            for name, value in model_dirs.items():
                try:
                    rel_dirs[name] = os.path.relpath(value, cwd)
                except ValueError:
                    rel_dirs[name] = value
            if not all(_is_ascii(value) for value in rel_dirs.values()):
                old_cwd = cwd
                try:
                    os.chdir(app_root())
                except Exception:
                    LOG.exception("切换工作目录失败，继续使用绝对路径")
                    old_cwd = None
                rel_dirs = {name: f"models/{name}" for name in model_dirs}
            model_dirs = rel_dirs
            LOG.info("模型路径含非 ASCII 字符，改用相对路径加载: %s", model_dirs)

        kwargs = dict(
            use_angle_cls=self.use_angle_cls,
            lang=self.lang,
            det_model_dir=model_dirs["det"],
            rec_model_dir=model_dirs["rec"],
            show_log=False,
            use_gpu=False,
            cpu_threads=threads,
            enable_mkldnn=self.enable_mkldnn,
            rec_batch_num=self.rec_batch_num,
            det_limit_side_len=self.det_limit_side_len,
            det_limit_type=self.det_limit_type,
            drop_score=self.drop_score,
        )
        if self.model_paths["cls"].exists():
            # 即使不启用方向分类，也显式传入目录，避免 PaddleOCR 尝试联网下载
            kwargs["cls_model_dir"] = model_dirs["cls"]
        LOG.info("初始化 PaddleOCR: %s", {k: v for k, v in kwargs.items() if "dir" not in k})
        try:
            try:
                self._engine = PaddleOCR(**kwargs)
            except TypeError:
                # 兼容旧版本参数差异
                kwargs.pop("enable_mkldnn", None)
                kwargs.pop("det_limit_type", None)
                self._engine = PaddleOCR(**kwargs)
                LOG.warning("PaddleOCR 参数兼容模式初始化")
            # 立即做一次空跑，确保预测器在当前工作目录下完成模型加载
            try:
                self._engine.ocr(np.full((32, 160, 3), 255, np.uint8), cls=False)
            except Exception:
                LOG.exception("OCR 初始化自检失败（不影响后续识别）")
        finally:
            if old_cwd is not None:
                try:
                    os.chdir(old_cwd)
                except Exception:
                    LOG.exception("恢复工作目录失败: %s", old_cwd)

    def warmup(self) -> float:
        dummy = np.full((64, 320, 3), 255, np.uint8)
        start = time.perf_counter()
        try:
            self.recognize(dummy)
        except Exception:
            LOG.exception("OCR 预热失败")
        return time.perf_counter() - start

    def recognize(self, image: np.ndarray) -> OcrResult:
        if self._engine is None:
            self.load()
        start = time.perf_counter()
        try:
            raw = self._engine.ocr(image, cls=self.use_angle_cls)
            lines, error = _parse_paddle_result(raw)
        except Exception as exc:
            LOG.exception("OCR 识别失败")
            return OcrResult("", 0.0, [], self.name, (time.perf_counter() - start) * 1000, str(exc))
        elapsed = (time.perf_counter() - start) * 1000
        text = _join_lines(lines)
        scores = [ln.score for ln in lines if ln.text]
        score = float(sum(scores) / len(scores)) if scores else 0.0
        return OcrResult(text, score, lines, self.name, elapsed, error)

    def close(self) -> None:
        self._engine = None


class RapidOcrEngine(BaseOcrEngine):
    """可选兜底引擎（RapidOCR / ONNXRuntime）。未安装时自动跳过。"""

    name = "rapid"
    version = "ppocr-onnx"

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self._engine = None

    def available(self) -> tuple[bool, str]:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception as exc:
            return False, f"RapidOCR 未安装：{exc}"
        model_file = resource_path("models", "rapid", "ch_PP-OCRv4_rec_infer.onnx")
        if not model_file.exists():
            return False, "缺少 RapidOCR 模型"
        return True, ""

    def load(self) -> None:
        ok, reason = self.available()
        if not ok:
            raise OcrUnavailable(reason)
        import rapidocr_onnxruntime

        self._engine = rapidocr_onnxruntime.RapidOCR()

    def recognize(self, image: np.ndarray) -> OcrResult:
        if self._engine is None:
            self.load()
        start = time.perf_counter()
        try:
            result, _elapse = self._engine(image)
        except Exception as exc:
            LOG.exception("RapidOCR 识别失败")
            return OcrResult("", 0.0, [], self.name, (time.perf_counter() - start) * 1000, str(exc))
        lines: list[OcrLine] = []
        for item in result or []:
            try:
                box, text, score = item[0], item[1], item[2]
                lines.append(OcrLine(str(text), float(score), _box_to_list(box)))
            except Exception:
                continue
        scores = [ln.score for ln in lines]
        return OcrResult(
            _join_lines(lines),
            float(sum(scores) / len(scores)) if scores else 0.0,
            lines,
            self.name,
            (time.perf_counter() - start) * 1000,
        )


def create_engine(cfg: dict) -> BaseOcrEngine:
    """按配置创建 OCR 引擎；auto 模式优先 Paddle，失败时尝试 Rapid。"""
    engine_cfg = dict(cfg or {})
    preferred = str(engine_cfg.get("engine", "auto") or "auto").lower()
    if preferred == "rapid":
        engine = RapidOcrEngine(engine_cfg)
        ok, reason = engine.available()
        if not ok:
            raise OcrUnavailable(reason)
        return engine
    paddle = PaddleOcrEngine(engine_cfg)
    ok, reason = paddle.available()
    if ok:
        return paddle
    if preferred == "paddle":
        raise OcrUnavailable(reason)
    rapid = RapidOcrEngine(engine_cfg)
    ok2, reason2 = rapid.available()
    if ok2:
        LOG.warning("PaddleOCR 不可用（%s），回退 RapidOCR", reason)
        return rapid
    raise OcrUnavailable(f"{reason}；{reason2}")


def models_status() -> dict:
    info = {}
    for name in ("det", "rec", "cls"):
        path = models_dir() / name
        files = list(path.glob("*")) if path.exists() else []
        info[name] = {
            "path": str(path),
            "exists": path.exists(),
            "files": len(files),
            "size_mb": round(sum(f.stat().st_size for f in files if f.is_file()) / (1024 * 1024), 1),
        }
    return info

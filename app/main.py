"""程序入口：初始化主题、主窗口与异常兜底。

支持：
    python -m app.main [视频路径]
    python -m app.main --screenshot out.png [视频路径]
    python -m app.main --selftest 视频 --out 导出目录 [--shots 截图目录] [--roi x,y,w,h]
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import traceback
from pathlib import Path

LOG = logging.getLogger(__name__)


def _bootstrap_environment() -> None:
    """在导入 Qt / Paddle 之前准备好运行时环境。"""
    from .paths import data_root, models_dir, tools_dir

    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("GLOG_minloglevel", "2")
    os.environ.setdefault("FLAGS_use_mkldnn", "1")
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    # Paddle 在 import 时会尝试创建 ~/.cache/paddle/dataset，提前创建并容错
    try:
        Path.home().joinpath(".cache", "paddle", "dataset").mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    for path in (data_root(), tools_dir(), models_dir()):
        try:
            Path(path).mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


def _install_exception_hook(app) -> None:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QMessageBox

    boxes: list = []

    def hook(exc_type, exc_value, exc_tb):
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logging.getLogger("uncaught").error("未捕获异常:\n%s", text)
        try:
            # 非模态提示，避免 exec() 嵌套事件循环阻塞主界面
            box = QMessageBox()
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle("程序出现异常")
            box.setText("发生了一个未处理的错误，详细信息已写入日志。")
            box.setInformativeText(str(exc_value)[:600])
            box.setAttribute(Qt.WA_DeleteOnClose, True)
            box.show()
            boxes.append(box)
            if len(boxes) > 5:
                boxes.pop(0)
            QTimer.singleShot(12000, box.close)
        except Exception:
            pass

    sys.excepthook = hook


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="字幕 OCR 提取与校对")
    parser.add_argument("video", nargs="?", help="可选：启动时打开的本地视频")
    parser.add_argument("--screenshot", help="截图保存路径（启动后自动退出）")
    parser.add_argument("--selftest", help="自测：自动加载视频并完成识别与导出")
    parser.add_argument("--out", help="自测导出目录")
    parser.add_argument("--shots", help="自测截图目录")
    parser.add_argument("--roi", default="0.06,0.80,0.88,0.12", help="自测框选区域 x,y,w,h（相对坐标）")
    parser.add_argument("--profile", default="", choices=["", "fast", "balanced", "precise"])
    parser.add_argument("--force", action="store_true", help="自测时忽略缓存")
    parser.add_argument("--asr", action="store_true", help="启动时开启语音辅助")
    parser.add_argument("--asr-model", default="", choices=["", "off", "tiny", "base", "small"],
                        help="启动时设置语音模型档位")
    return parser.parse_args(argv)


def _run_selftest(window, args: argparse.Namespace) -> None:
    """通过真实的 UI 流程跑一遍：加载 → 框选 → 识别 → 导出 → 截图。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    shots = Path(args.shots or (Path(args.out or ".") / "shots"))
    shots.mkdir(parents=True, exist_ok=True)
    out_dir = Path(args.out or (Path.cwd() / "selftest_output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    qapp = QApplication.instance()

    try:
        roi = [float(v) for v in args.roi.split(",")]
        if len(roi) != 4:
            raise ValueError
    except Exception:
        roi = [0.06, 0.80, 0.88, 0.12]

    state = {"done": False}

    def shot(name: str) -> None:
        try:
            window.grab().save(str(shots / name), "PNG")
            LOG.info("已保存截图 %s", shots / name)
        except Exception:
            LOG.exception("截图失败")

    def finish(code: int, message: str = "") -> None:
        if state["done"]:
            return
        state["done"] = True
        if message:
            LOG.info("SELFTEST %s", message)
            print(f"SELFTEST_RESULT {message}")
        shot("selftest_final.png")
        try:
            window.close()
        except Exception:
            pass
        QTimer.singleShot(300, lambda: qapp.exit(code))

    def on_processing_finished(result) -> None:
        shot("selftest_processed.png")
        count = len(getattr(result, "segments", []) or [])
        print(f"SELFTEST_SEGMENTS {count}")
        print(f"SELFTEST_CANCELLED {bool(getattr(result, 'cancelled', False))}")
        if count == 0:
            finish(6, "未识别到字幕")
            return
        try:
            window._export_to(str(out_dir), ["csv", "xlsx", "srt", "txt"], base_name="selftest_字幕")
        except Exception as exc:
            LOG.exception("自测导出失败")
            finish(3, f"导出失败: {exc}")

    def on_export_finished(result) -> None:
        files = result.get("files") or []
        print(f"SELFTEST_EXPORT {len(files)}")
        for file in files:
            print(f"SELFTEST_FILE {file}")
        finish(0 if files else 4, f"导出 {len(files)} 个文件")

    window.processing_finished.connect(on_processing_finished)
    window.export_finished.connect(on_export_finished)
    window.processing_failed.connect(lambda msg: finish(7, f"识别失败: {msg}"))
    window.export_failed.connect(lambda msg: finish(8, f"导出失败: {msg}"))

    def start() -> None:
        if not window.load_video_path(args.selftest):
            finish(2, "无法加载视频")
            return
        window.set_regions_relative([tuple(roi)])
        QTimer.singleShot(700, lambda: shot("selftest_ready.png"))
        QTimer.singleShot(1200, lambda: window.start_processing(force_rerun=args.force))
        for delay in (5200, 9000, 14000):
            QTimer.singleShot(delay, lambda d=delay: shot(f"selftest_progress_{d // 1000}s.png"))

    QTimer.singleShot(600, start)
    QTimer.singleShot(20 * 60 * 1000, lambda: finish(5, "自测超时"))


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    _bootstrap_environment()

    from .logging_setup import setup_logging
    from .paths import APP_TITLE, data_root, ffmpeg_path, models_dir

    setup_logging()
    LOG.info("启动 %s，数据目录 %s", APP_TITLE, data_root())

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication

    from .config import manager
    from .ui import icons
    from .ui.main_window import MainWindow
    from .ui.theme import apply_theme

    app = QApplication(sys.argv[:1] + [])
    app.setApplicationName("SubtitleOCR")
    app.setApplicationDisplayName(APP_TITLE)
    app.setOrganizationName("SubtitleOCR")
    app.setWindowIcon(icons.app_icon())
    apply_theme(app)
    _install_exception_hook(app)

    config = manager()
    if args.profile:
        config.set_profile(args.profile)
    if args.asr or args.asr_model:
        asr_cfg = dict(config.section("asr"))
        if args.asr:
            asr_cfg["enabled"] = True
        if args.asr_model == "off":
            asr_cfg["enabled"] = False
        elif args.asr_model:
            asr_cfg["enabled"] = True
            asr_cfg["model"] = args.asr_model
        config.update({"asr": asr_cfg})

    window = MainWindow(config)
    window.show()

    if args.screenshot:
        from PySide6.QtCore import QTimer

        target = Path(args.screenshot)
        target.parent.mkdir(parents=True, exist_ok=True)

        def take() -> None:
            if args.video:
                window.load_video_path(args.video)
            QTimer.singleShot(900, lambda: (window.grab().save(str(target), "PNG"), app.quit()))

        QTimer.singleShot(500, take)
        return app.exec()

    if args.selftest:
        if not ffmpeg_path():
            LOG.error("未找到 ffmpeg")
            return 2
        if not (Path(models_dir()) / "det").exists():
            LOG.error("未找到离线 OCR 模型")
            return 2
        _run_selftest(window, args)
        return app.exec()

    if args.video:
        window.load_video_path(args.video)

    # 首次启动检查
    warnings: list[str] = []
    if not ffmpeg_path():
        warnings.append("未找到 FFmpeg（tools 目录）")
    if not (Path(models_dir()) / "rec").exists():
        warnings.append("未找到 OCR 离线模型（models 目录）")
    if warnings:
        window._toast.show("运行环境不完整", "；".join(warnings), "error", 8000)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

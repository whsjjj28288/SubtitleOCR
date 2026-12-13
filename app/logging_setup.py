"""日志初始化。"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from .paths import APP_NAME, logs_root

_CONFIGURED = False


def setup_logging(level: int = logging.INFO, console: bool | None = None) -> Path:
    """初始化文件 + 控制台日志，返回日志文件路径。"""
    global _CONFIGURED
    log_file = logs_root() / "app.log"
    if _CONFIGURED:
        return log_file

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    try:
        fh = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:
        pass

    if console is None:
        console = sys.stderr is not None and not getattr(sys, "frozen", False)
    if console:
        sh = logging.StreamHandler()
        sh.setLevel(level)
        sh.setFormatter(fmt)
        root.addHandler(sh)

    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.getLogger("paddle").setLevel(logging.WARNING)
    logging.getLogger("ppocr").setLevel(logging.WARNING)
    _CONFIGURED = True
    logging.getLogger(__name__).info("%s 日志初始化完成 -> %s", APP_NAME, log_file)
    return log_file

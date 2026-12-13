"""统一路径解析模块。

所有资源路径都通过本模块计算，保证：
* 源码运行、PyInstaller 打包、便携 Python 运行时三种形态都能找到资源；
* 不写死任何盘符 / 绝对路径；
* 缓存与日志写到用户可写目录，解压到只读目录也能工作。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_NAME = "SubtitleOCR"
APP_TITLE = "字幕 OCR 提取与校对"
APP_VERSION = "1.1.0"
PIPELINE_VERSION = 3


def is_frozen() -> bool:
    """是否为 PyInstaller 打包后的可执行文件。"""
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """程序根目录（含 start.bat / runtime / tools / models 的目录）。"""
    if is_frozen():
        # onedir 形态：exe 所在目录；onefile 形态：解包目录
        if hasattr(sys, "_MEIPASS") and getattr(sys, "frozen", False):
            meipass = Path(sys._MEIPASS)  # type: ignore[attr-defined]
            if (meipass / "app").exists():
                return meipass
        return Path(sys.executable).resolve().parent
    # 源码运行：app/paths.py -> 项目根目录
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """资源路径（兼容打包后的临时解包目录）。"""
    root = app_root()
    candidate = root.joinpath(*parts)
    if candidate.exists():
        return candidate
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        alt = Path(sys._MEIPASS).joinpath(*parts)  # type: ignore[attr-defined]
        if alt.exists():
            return alt
    return candidate


def tools_dir() -> Path:
    return app_root() / "tools"


def models_dir() -> Path:
    return app_root() / "models"


def runtime_dir() -> Path:
    return app_root() / "runtime"


def _is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_test_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


def data_root() -> Path:
    """用户数据目录：%LOCALAPPDATA%\\SubtitleOCR，失败时回退到临时目录。

    可用环境变量 ``SUBOCR_DATA_DIR`` 覆盖（便携使用时可指向 U 盘目录）。
    """
    override = os.environ.get("SUBOCR_DATA_DIR")
    if override:
        path = Path(override).expanduser()
        if _is_writable(path):
            return path
    candidates: list[Path] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / APP_NAME)
    candidates.append(Path.home() / f".{APP_NAME.lower()}")
    candidates.append(Path(tempfile.gettempdir()) / APP_NAME)
    candidates.append(app_root() / "userdata")
    for cand in candidates:
        if _is_writable(cand):
            return cand
    # 理论上不会到这里
    fallback = Path(tempfile.mkdtemp(prefix=f"{APP_NAME}_"))
    return fallback


def cache_root() -> Path:
    path = data_root() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_root() -> Path:
    path = data_root() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return data_root() / "config.json"


def exports_root() -> Path:
    path = data_root() / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_executable(name: str) -> str | None:
    """在 tools 目录中查找可执行文件，找不到则回退系统 PATH。"""
    exe = name + (".exe" if os.name == "nt" and not name.lower().endswith(".exe") else "")
    local = tools_dir() / exe
    if local.exists():
        return str(local)
    return shutil.which(exe)


def ffmpeg_path() -> str | None:
    return find_executable("ffmpeg")


def ffprobe_path() -> str | None:
    return find_executable("ffprobe")


def hide_console_kwargs() -> dict:
    """子进程窗口隐藏参数（Windows）。"""
    if os.name != "nt":
        return {}
    import subprocess

    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    return {
        "startupinfo": info,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }


def environment_report() -> dict:
    """自检信息，用于状态栏 / 性能日志。"""
    ff = ffmpeg_path()
    fp = ffprobe_path()
    return {
        "app_root": str(app_root()),
        "data_root": str(data_root()),
        "cache_root": str(cache_root()),
        "python": sys.version.split()[0],
        "frozen": is_frozen(),
        "ffmpeg": ff or "",
        "ffprobe": fp or "",
        "models_dir": str(models_dir()),
        "tools_dir": str(tools_dir()),
    }

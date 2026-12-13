"""运行时瘦身：删除本项目用不到的 Qt 模块、pip、Python 开发头文件等。

原则：只删除「我们确认不 import、且不是 Qt 平台插件依赖」的东西；
删除后必须通过 GUI 启动 + OCR 冒烟测试。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "build" / "runtime"
SP = RUNTIME / "Lib" / "site-packages"
PS = SP / "PySide6"

PYSIDE_PREFIXES = [
    "Qt6WebEngine", "QtWebEngine", "Qt6Quick", "QtQuick", "Qt6Qml", "QtQml",
    "Qt6Designer", "QtDesigner", "Qt6Pdf", "QtPdf", "Qt6Charts", "QtCharts",
    "Qt6DataVisualization", "QtDataVisualization", "Qt6Sensors", "QtSensors",
    "Qt6Serial", "QtSerial", "Qt6Bluetooth", "QtBluetooth", "Qt6Positioning",
    "QtPositioning", "Qt6RemoteObjects", "QtRemoteObjects", "Qt6Scxml", "QtScxml",
    "Qt6StateMachine", "QtStateMachine", "Qt6Test", "QtTest", "Qt6TextToSpeech",
    "QtTextToSpeech", "Qt6Sql", "QtSql", "Qt3D", "Qt63D",
    "pyside6qml", "qmlcachegen", "qmlformat", "qmlimportscanner", "qmllint",
    "qmlls", "qmltyperegistrar", "designer.exe",
]

PYSIDE_DIRS = ["qml", "plugins/qmltooling", "plugins/scxmldatamodel", "plugins/renderplugins",
               "plugins/sceneparsers", "plugins/geometryloaders", "plugins/assetimporters",
               "plugins/designer", "plugins/position", "plugins/sensors", "plugins/sqldrivers",
               "plugins/canbus", "plugins/texttospeech", "plugins/renderers"]

SP_DIRS = ["pip", "Cython", "paddle/include", "PySide6/include", "PySide6/typesystems"]

RUNTIME_DIRS = ["include", "libs", "tcl", "Lib/tkinter", "Lib/idlelib", "Lib/test", "Lib/turtledemo"]


def dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    if path.is_file():
        return path.stat().st_size / (1024 * 1024)
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return total / (1024 * 1024)


def remove(path: Path, removed: list[tuple[str, float]]) -> None:
    if not path.exists():
        return
    size = dir_size_mb(path)
    if path.is_dir():
        # Windows 下 pip 安装的文件可能带只读属性，rmtree 会静默失败
        for child in list(path.rglob("*")):
            try:
                child.chmod(0o777)
            except OSError:
                pass
        try:
            path.chmod(0o777)
        except OSError:
            pass
        shutil.rmtree(path, ignore_errors=True)
    else:
        try:
            path.chmod(0o777)
            path.unlink()
        except OSError:
            return
    if path.exists():
        print(f"  [失败] 无法删除 {path}")
        return
    removed.append((str(path.relative_to(ROOT)), size))


def main() -> int:
    removed: list[tuple[str, float]] = []

    for entry in list(PS.iterdir()):
        if any(entry.name.startswith(prefix) for prefix in PYSIDE_PREFIXES):
            remove(entry, removed)

    for rel in PYSIDE_DIRS:
        remove(PS / rel, removed)

    for rel in SP_DIRS:
        remove(SP / rel, removed)

    for rel in RUNTIME_DIRS:
        remove(RUNTIME / rel, removed)

    # 大体积且运行期无用的第三方包（paddleocr 只在训练/PDF 分支用到）
    for name in ("pymupdf", "fitz", "pdf2docx", "pymupdf4llm", "pymupdf_layout",
                 "visualdl", "matplotlib", "mpl_toolkits", "onnxruntime", "flask",
                 "flask_babel", "werkzeug", "jinja2", "babel", "docx", "pip"):
        remove(SP / name, removed)

    for pattern in ("*.dist-info", "*.pth"):
        for entry in SP.glob(pattern):
            name = entry.name.lower()
            if any(key in name for key in ("pymupdf", "pdf2docx", "visualdl", "matplotlib",
                                           "onnxruntime", "flask", "babel", "python-docx",
                                           "opencv-python-", "opencv-contrib")):
                remove(entry, removed)

    # 清理字节码与调试符号
    pycache = 0
    for path in list(RUNTIME.rglob("__pycache__")):
        remove(path, removed)
        pycache += 1
    for suffix in ("*.pyc", "*.pdb", "*.pyi"):
        for path in list(SP.rglob(suffix)) if suffix == "*.pyi" else list(RUNTIME.rglob(suffix)):
            try:
                path.unlink()
            except OSError:
                pass

    total = sum(size for _name, size in removed)
    print(f"删除 {len(removed)} 项，释放约 {total:.0f} MB（其中 __pycache__ {pycache} 个）")
    for name, size in sorted(removed, key=lambda x: -x[1])[:18]:
        print(f"  {size:8.1f} MB  {name}")
    print(f"runtime 现在约 {dir_size_mb(RUNTIME) / 1024:.2f} GB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

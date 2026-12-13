"""回归测试：设置对话框保存（root 标量 + 分节字典混合）不应抛异常。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("SUBOCR_APP_ROOT") or (Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QSpinBox  # noqa: E402

from app.config import manager  # noqa: E402
from app.ui.settings_dialog import SettingsDialog  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv[:1])
    apply_theme(app)
    cfg = manager()
    cfg.clear_overrides()
    cfg.set_profile("balanced")

    dialog = SettingsDialog()
    # 模拟用户修改：root 级抽帧间隔、scan 分节线程数、preprocess 复选框
    dialog._fields["frame_interval"][1].setValue(1.3)
    dialog._fields["threads"][1].setValue(3)
    dialog._fields["denoise"][1].setChecked(False)
    dialog._fields["similarity_threshold"][1].setValue(0.9)
    try:
        dialog._save()
    except Exception as exc:  # noqa: BLE001
        print("SAVE FAILED:", type(exc).__name__, exc)
        return 1

    overrides = cfg.overrides()
    print("overrides:", overrides)
    ok = (
        abs(float(overrides.get("frame_interval", 0)) - 1.3) < 1e-6
        and int((overrides.get("scan") or {}).get("threads", 0)) == 3
        and (overrides.get("preprocess") or {}).get("denoise") is False
        and abs(float(overrides.get("similarity_threshold", 0)) - 0.9) < 1e-6
    )
    print("effective:", cfg.get("frame_interval"), cfg.section("scan").get("threads"),
          cfg.section("preprocess").get("denoise"), cfg.get("similarity_threshold"))
    print("dialog accepted:", dialog.result())

    # 再打开一次、不做修改直接保存，也不应报错
    dialog2 = SettingsDialog()
    try:
        dialog2._save()
        print("second save ok")
    except Exception as exc:  # noqa: BLE001
        print("SECOND SAVE FAILED:", type(exc).__name__, exc)
        return 1

    cfg.clear_overrides()
    print("RESULT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

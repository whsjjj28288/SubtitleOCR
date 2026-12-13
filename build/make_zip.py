"""把便携目录压成 zip（排除缓存/测试/字节码），带进度输出。"""
from __future__ import annotations

import os
import sys
import time
import zipfile
from pathlib import Path

EXCLUDE_DIRS = {
    "__pycache__", ".git", ".idea", ".vs", "build", "dist", "test_media",
    "test_data", "test_data_hard", "selftest_out", "shots", "logs", "userdata",
    ".pytest_cache", ".mypy_cache",
}
EXCLUDE_SUFFIX = {".pyc", ".pyo", ".pdb", ".log", ".tmp", ".bak"}
EXCLUDE_NAMES = {"Thumbs.db", ".DS_Store", "desktop.ini"}


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in EXCLUDE_DIRS and not d.startswith(".tmp")
        ]
        for name in filenames:
            path = Path(dirpath) / name
            if name in EXCLUDE_NAMES:
                continue
            if path.suffix.lower() in EXCLUDE_SUFFIX:
                continue
            if name.startswith("~$"):
                continue
            yield path


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: make_zip.py <源目录> [输出zip] [压缩级别]")
        return 2
    src = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else src.with_suffix(".zip")
    level = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    if not src.is_dir():
        print(f"源目录不存在: {src}")
        return 2
    if out.exists():
        out.unlink()

    files = list(iter_files(src))
    total_bytes = sum(p.stat().st_size for p in files)
    print(f"打包 {src}")
    print(f"文件数 {len(files)}，原始大小 {total_bytes / 1024 / 1024:.0f} MB，压缩级别 {level}")

    started = time.time()
    written = 0
    last_report = 0.0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level,
                         allowZip64=True) as zf:
        for index, path in enumerate(files, start=1):
            arc = Path("SubtitleOCR") / path.relative_to(src)
            zf.write(path, arc.as_posix())
            written += path.stat().st_size
            now = time.time()
            if now - last_report > 3 or index == len(files):
                last_report = now
                print(f"  {index}/{len(files)}  {written / 1024 / 1024:.0f} MB "
                      f"({written / max(1, total_bytes) * 100:.0f}%)  {path.name[:50]}")
    size_mb = out.stat().st_size / 1024 / 1024
    print(f"完成: {out}  {size_mb:.0f} MB  用时 {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

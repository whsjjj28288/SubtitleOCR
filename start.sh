#!/usr/bin/env bash
# 非 Windows 平台的启动脚本（可选）。
# 注意：随包附带的 runtime 是 Windows 版，本脚本需要本机已有 Python 3.10+ 并按 requirements.txt 安装依赖。
set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"
export PATH="$ROOT/tools:$PATH"
export PYTHONUTF8=1

PY=""
for cand in "runtime/bin/python3" "python3" "python"; do
    if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
    if [ -x "$ROOT/$cand" ]; then PY="$ROOT/$cand"; break; fi
done

if [ -z "$PY" ]; then
    echo "[错误] 未找到 Python。请安装 Python 3.10+ 并执行：pip install -r requirements.txt"
    exit 1
fi

if ! "$PY" -c "import PySide6" >/dev/null 2>&1; then
    echo "[错误] 缺少依赖，请执行：$PY -m pip install -r requirements.txt"
    exit 1
fi

if [ ! -x "$ROOT/tools/ffmpeg" ]; then
    echo "[提示] tools 目录下没有 ffmpeg，将尝试使用系统 PATH 中的 ffmpeg。"
fi

exec "$PY" -m app.main "$@"

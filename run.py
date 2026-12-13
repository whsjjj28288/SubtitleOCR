"""便捷入口：runtime\\python.exe run.py [参数]"""
from __future__ import annotations

import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())

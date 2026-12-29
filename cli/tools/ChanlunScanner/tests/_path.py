"""测试引导：把 src 目录加入 sys.path，使 unittest 可直接导入 chanlunascan 包。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

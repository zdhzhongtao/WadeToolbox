"""兼容入口：历史脚本与测试按 ``bt.*`` 导入严格回测引擎。

规范实现已迁入 ``chanlunascan.strategy_lab.bt``（见
``src/chanlunascan/strategy_lab/bt/``）。这里仅扩展包搜索路径，使
``bt.data`` / ``bt.engine`` / ``bt.strategies`` 等旧导入名继续可用，
不复制任何模块代码，避免双份口径漂移。

新代码请直接使用 ``chanlunascan.strategy_lab`` 适配层或
``chanlunascan.strategy_lab.bt``。
"""

from __future__ import annotations

from pathlib import Path

_CANONICAL_BT = (
    Path(__file__).resolve().parent.parent
    / "chanlunascan"
    / "strategy_lab"
    / "bt"
)

# 让 `bt.<submodule>` 从规范目录解析；本文件自身仍是 bt 包初始化。
__path__ = [str(_CANONICAL_BT)]

__all__ = ["__path__"]

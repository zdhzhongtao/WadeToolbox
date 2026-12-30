"""图表数据导出子包：为网页 K 线图提供纯函数结构转换。

本包只负责把引擎结果 (:class:`ChanlunResult`) 映射为前端可消费的 dict 结构，
不写服务、不写前端、不做网络与 I/O。输出为技术候选结构，非投资建议。
"""

from __future__ import annotations

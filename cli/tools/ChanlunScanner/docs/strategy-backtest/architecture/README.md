# 架构审计与方案设计产物（2026-12-31）

只读审计 `work/scanner`、`work/data-archive`、`work/backtest` 后形成。未修改现有源码/源数据库，未联网，未执行 git 操作。

## 阅读顺序

1. [current_capability_audit.md](./current_capability_audit.md) — 需求 10 项逐项映射（已支持/部分/缺失/需改造）+ 证据路径 + 关键判断。
2. [target_architecture.md](./target_architecture.md) — 分层架构、单体+SQLite/WAL 可行性、迁移触发条件、清理边界、风险。
3. [paper_trading_schema.sql](./paper_trading_schema.sql) — 模拟盘业务库可执行 DDL（14 表，含策略版本/任务/宇宙/参数/信号/订单/成交/持仓/权益/运行/清理审计）。
4. [api_and_frontend_plan.md](./api_and_frontend_plan.md) — 页面 IA、REST API、K 线买卖点数据结构、对比指标、清理交互、停牌过滤。
5. [implementation_roadmap.md](./implementation_roadmap.md) — M0–M6 里程碑、验收标准、预计文件与风险；建议先做 M0+M1 最小子集。
6. [architecture_diagram.mmd](./architecture_diagram.mmd) — 总体数据流 Mermaid 图。

## 校验脚本

- `scripts/validate_paper_schema.py`：在临时 SQLite 上执行 DDL，校验表/索引/视图、唯一约束、RESTRICT/CASCADE 与清理顺序。
  运行：`python3 scripts/validate_paper_schema.py`（不连接行情源库）。

## 关键结论摘要

- 已具备：单份行情库（Wind 前复权 + 新浪不复权双源）、日 K 增量 upsert/断点/文件锁、手工 SQLite 备份、缠论引擎与“确认日”研究口径、事件驱动回测内核、5 个通用策略。
- 缺失：定时调度、周/月/分钟 K 数据、模拟盘持久化与引擎、Web API/前端/K 线交互图、多任务对比持久化、一键清理、历史退市/停牌/公司事件、策略参数版本化。
- 边界：当前仅盘后日 K，非实时；`active_flag` 是当前清单，不能识别历史退市；模拟盘是本地假设成交，不接券商、不自动下单、不承诺收益。

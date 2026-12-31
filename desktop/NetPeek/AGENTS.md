# NetPeek — AI 开发规则与文档索引

## 强制红线
1. **静态分析安全**：严禁 `Assembly.Load*`、反射实例化或执行目标静态构造函数。
2. **禁止全量反编译比对**：必须走 `File Pairing → SHA-256 → Metadata → Signature → Normalized IL → On-Demand Decompile`。
3. **准确性优先**：无法确认语义相同一律标 `Unknown`（禁静默标 `Unchanged`）；启发式判断标 `Heuristic`。
4. **分层解耦**：业务逻辑禁入 WPF View；ViewModel 不直接承担分析引擎；通用分析不依赖平台适配器。
5. **UI 规范**：Cool Graphite 双主题令牌（默认浅色）、4px 网格、禁硬编码色值/渐变/发光/Emoji、全虚拟化与后台异步可取消。
6. **P5 前置条件**：开发 D365 F&O 适配器前必须向用户索取真实 `PackagesLocalDirectory` / 元数据 XML 样例。
7. **提交红线**：遵守仓库根 `AGENTS.md`（确认前禁 `git commit`/`git push`，禁 `git tag`）。

## 文档索引
- 核心设计与规范：`docs/DESIGN.md`
- 用户与 CLI 指南：`docs/USER-GUIDE.md`
- 第三方依赖许可：`docs/THIRD-PARTY-NOTICES.md`

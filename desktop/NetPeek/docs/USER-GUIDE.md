# NetPeek 使用指南（USER-GUIDE）

NetPeek 是一款面向 `.NET Framework` / `.NET 10` 程序集与 **Dataverse 插件解决方案 ZIP** 的纯静态反编译、全文搜索、引用分析与差异比对桌面工作台（同时提供命令行工具 `cli\netpeek.exe`）。

> **安全红线说明**：NetPeek 全程只使用 `System.Reflection.Metadata` / `PEReader` / `ICSharpCode.Decompiler` 纯静态读取，**绝不执行 `Assembly.Load` 或运行目标程序集代码**；压缩包解压内置 ZIP Slip / 符号链接 / ZIP Bomb 防护；Dataverse 的 `SecureConfiguration` 与 `Configuration`（Unsecure）仅存储 **SHA-256 哈希摘要**，不落盘或显示明文凭据。

---

## 1. 四大工作区面板

| 面板 | 作用 |
|------|------|
| **程序集** | 浏览已加载的 DLL / EXE / `.netmodule` 的命名空间、类型、成员与嵌入资源。点击节点即可查看 C# / IL / 双栏视图；支持右键级/工具栏「查引用」与「导出代码」（生成 `.sln` / `.csproj` / `.cs`）。 |
| **搜索** | 基于本地 SQLite FTS5 全文索引，按 **全部 / 类型 / 成员 / 字符串 / 代码** 快速搜索并跳转到反编译代码。 |
| **差异** | 对两个 DLL、目录、ZIP 或 Dataverse Solution ZIP 执行逐层比对（SHA-256 → Metadata → Normalized IL）。点击修改成员打开按需 **双栏 C# / IL Diff**；若为 Dataverse 方案比对，底部单独显示 **Dataverse 步骤配置差异**。 |
| **DV** | 专为 Dataverse Solution ZIP（无需安装或调用 `pac.exe`）与 `pac solution unpack` 目录设计，列出所有插件类型、静态 SDK 调用/常量提取结果及注册步骤。 |

---

## 2. Dataverse Solution ZIP 标准操作流

1. **打开方案**：点击顶部 **Dataverse** 按钮，或直接将 `Solution.zip` 拖入主窗口。
2. **点击插件直接看代码**：在左侧「识别到的插件类型」列表中点击任意 `IPlugin` / `CodeActivity` / `PluginBaseClass`，右侧立即反编译显示 C# 逻辑；代码上方横幅同步展示静态提取的：
   - 实体逻辑名（`Entity` / `EntityReference`）
   - 字段逻辑名（`Entity["field"]` / `GetAttributeValue` / `Contains`）
   - `QueryExpression` / `FetchXML`
   - `IOrganizationService` 调用与 `IPluginExecutionContext` 成员
3. **点击步骤定位代码与脱敏配置**：在左侧「注册步骤」列表中点击任意步骤，会自动匹配并反编译对应插件类，同时在顶部横幅展示 `Message`、`PrimaryEntity`、`Stage`、`Mode`、`Rank`、`FilteringAttributes`、Pre/Post `Images` 及脱敏后的配置 SHA-256 指纹。若步骤引用的插件类不在当前包 DLL 内，右侧会打开元数据摘要页并明确提示。
4. **载入程序集树**：点击 DV 顶部 **载入程序集树**，将方案内全部插件 DLL 一键加载到「程序集」树并建立 FTS5 索引，便于查看普通 Helper 类、执行「查引用」或点击顶部 **导出代码** 导出 `.sln` / `.csproj` / `.cs`。
5. **提取 DLL 与 XML**：点击 DV 顶部 **提取 DLL**，选择本地目录即可安全导出 `PluginAssemblies\*.dll`、`solution.xml` 与 `customizations.xml`。
6. **双版本方案比对**：点击 DV 顶部 **方案比对**，当前方案自动预填为 `Source A`，选择另一版本 ZIP 作为 `Source B`。比对完成后：
   - 上半部显示 DLL 代码级差异，点击任意修改成员可打开真实 **C# / IL 双栏 Diff**；
   - 底部独立显示 **Dataverse 步骤配置差异**（`FilteringAttributes`、`Stage`、`Mode`、`Rank`、`EnabledState`、`Images`、脱敏配置哈希变更等）。

> **提示**：NetPeek 会在会话期间保留当前打开方案 / 当前比对的临时解压 DLL，以确保点击任意项都可即时反编译 C# / IL；切换新方案/新比对或退出应用时自动清理临时目录（启动时也会自动清扫超过 24 小时的孤立临时目录）。

---

## 3. 快捷键速查

| 快捷键 | 功能 |
|--------|------|
| `Ctrl + O` | 打开 DLL / EXE / `.netmodule` |
| `Ctrl + T` | 聚焦左侧程序集树过滤框 |
| `Ctrl + F` | 当前反编译代码页内查找 |
| `Ctrl + Shift + F` | 切换到全局 FTS5 搜索面板 |
| `Ctrl + Shift + D` | 打开「新建比对」对话框 |
| `Alt + ←` / `Alt + →` | 标签页浏览后退 / 前进 |
| `F1` | 打开内置帮助窗口 |

---

## 4. 差异置信度与 CLI 退出码

### 置信度级别

- **`Exact`**：字节哈希、Metadata Token/Signature、XML 属性或已知 `SdkMessageId` GUID 精确匹配。
- **`Normalized`**：归一化 IL 等价（已排除元数据 Token 偏移与编译器噪声）。
- **`Heuristic`**：启发式匹配（例如同名重载或唯一 IL 哈希匹配），建议人工复核。
- **`Unknown`**：无法静态解析（如未知 `SdkMessageId` GUID、缺失 `.netmodule` 或触发压缩包安全限制跳过）。

### CLI 退出码优先级（高 → 低）

| 退出码 | 含义 |
|--------|------|
| `2` | 存在分析失败或异常 |
| `3` | 存在 `Unknown` 无法判定项 |
| `1` | 存在真实代码或配置差异 |
| `0` | 无实质代码/配置差异 |

---

## 5. CLI 常用命令

可执行文件位于安装目录的 `cli\netpeek.exe`（发布目录为 `dist\publish\cli\netpeek.exe`）：

```powershell
# 1. 程序集 / 目录 / ZIP 差异比对并导出 HTML 或 CSV（可按需分别调用）
netpeek compare Old.dll New.dll --report html --out diff.html --cache
netpeek compare Old.dll New.dll --report csv --out diff.csv --no-cache

# 2. 反编译指定类型或程序集头（--lang cs|il）
netpeek decompile Plugin.dll --type Namespace.MyPlugin --lang cs

# 3. FTS5 搜索符号或字符串常量（--kind all|type|member|stringliteral）
netpeek search Plugin.dll "qcm_status" --kind StringLiteral --limit 50

# 4. 导出 .sln / .csproj / .cs 源码工程
netpeek export Plugin.dll --out .\exported-src

# 5. 检查 Dataverse Solution ZIP / 解包目录 / 插件 DLL
netpeek dataverse inspect Solution.zip

# 6. 比对两个 Dataverse Solution ZIP（代码 + 步骤配置）
netpeek dataverse compare Sol_v1.zip Sol_v2.zip

# 7. 查看 / 清理本地 SQLite 缓存与版本信息
netpeek cache --stats
netpeek cache --clear
netpeek --version
```

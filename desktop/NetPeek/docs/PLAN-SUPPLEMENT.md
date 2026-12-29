# P2 补充与规范补充（原 ClaudePlan2.md 归档）

> 归档自 `C:\Users\zdhzh\Desktop\CopyJustDecompile\ClaudePlan2.md`，作为 NetPeek 正式计划补充条款。

## P2 补充：分析一致性与准确性

### 文件分析快照
每次分析必须建立 `AnalysisSnapshot`，记录：
- `FilePath`、`FileSize`、`LastModifiedTime`、`SHA256`
- `AnalysisStartTime`、`AnalysisEndTime`
- `EngineVersion`、`AnalysisVersion`

分析开始前和完成后必须检查文件完整性。如果文件在分析期间发生变化，本次分析结果不得作为有效结果缓存，必须重新分析或标记为失败。

### IL 标准化补充
必须处理以下 Metadata Operand：
- `MethodSpec`、`TypeSpec`、`MemberRef`、`ldtoken`、`calli`、`vararg`
- 泛型参数 Owner / Position
- 泛型方法实例化参数
- 浮点数常量精确表示（IEEE-754 bit 级精确编码）

分支目标必须使用方法内部规范化指令索引，不得直接使用原始 IL 字节偏移。

异常处理区域必须比较：
- `Try` 范围、`Handler` 范围、`Catch Type`、`Filter` 范围、`Finally` / `Fault` 类型

### 编译器生成成员归并策略
采用三级识别：
1. 能明确关联源方法：归并比较。
2. 能识别生成成员但无法关联源方法：独立比较。
3. 无法可靠识别：标记 `Unknown`。

不得因为生成成员无法归并而直接忽略其变化。

### 资源比较
资源比对必须考虑：`Resource Name`、`Resource Type`、`Resource Length`、`Resource Content Hash`。不能只比较资源名称和元数据。

### 分析准确性等级
增加 `AnalysisConfidence`：`Exact`、`Normalized`、`Heuristic`、`Partial`、`Unknown`。所有启发式判断必须在 UI 和报告中明确标识。

## CLI 规范补充
```
netpeek compare <sourceA> <sourceB> \
  --report html \
  --out "./report.html" \
  --cache \
  --verbose
```
退出码：`0`（无代码变化）、`1`（发现变化）、`2`（执行失败）、`3`（存在 Unknown）。优先级：`2 > 3 > 1 > 0`。

## 性能测试补充
- 记录实际 CPU、RAM、存储设备、操作系统和 Runtime 版本。
- 500 DLL 测试定义：Source A = 500 DLL，Source B = 500 DLL（总计最多 1000 DLL，总体积约 1GB），Release 配置，分别测试冷缓存、热缓存、部分变化；比对耗时与报告生成耗时分开记录。

# 财务小算盘 MoneyCalc

五合一本地财务计算器，输入即算（无「计算」按钮），完全不联网。WPF 单文件 exe，数据存 `%APPDATA%\MoneyCalc\`（`settings.json` 原子写 + `.bak`、`app.log` 512 KB 轮转）。快捷键：`Enter` 下一框、非输入区 `Ctrl+C` 复制结果。

## 五个面板

- **人民币大写**：支持千分位、负数、上限 `999,999,999,999.99`、四舍五入到分，严格遵循票据「整/零」规范。
- **工作日计算**：推算 ±N 工作日（周末自动顺延）、两日期工作日（含/不含端点）、日期差；内置 2025–2026 假日表（截止 2026-11），支持按行自定义、恢复或清空。
- **含税/不含税**：双向换算，快捷税率 `13/9/6/5/3/1%` + 任意小数，输出 2 位（保证 `不含税 + 税额 = 含税` 一分不差）与 4 位高精度值。
- **日期计算**：两日期差 + 加减天/月/年（月末对齐，如 `01-31 + 1月 = 02-28`）。
- **汇率换算**：纯手动汇率正/反算（4 位小数），可保存最多 20 条常用汇率（同币种对含反向去重）。

## 构建、测试与自检

```bash
dotnet build src/MoneyCalc/MoneyCalc.csproj -c Release
dotnet test  src/MoneyCalc/MoneyCalc.Tests/MoneyCalc.Tests.csproj
dotnet publish src/MoneyCalc/MoneyCalc.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true
MoneyCalc.exe --demo   # 4 条手算校验例，结果写 %APPDATA%\MoneyCalc\cli-result.txt
```

结构：`MoneyCalc.csproj`（WPF）+ `MoneyCalc.Core/`（零第三方依赖）+ `MoneyCalc.Tests/`（xUnit）。

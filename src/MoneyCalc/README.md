# 财务小算盘 MoneyCalc

五个日常财务计算器：人民币大写、工作日计算、含税/不含税换算、日期推算、汇率换算。输入即算（无「计算」按钮），完全不联网。WPF 单文件 exe，数据存 `%APPDATA%\MoneyCalc\`。详细用法见 [docs/使用说明.md](docs/使用说明.md)。

## 五个面板

- **人民币大写**：支持千分位、负数、四舍五入到分，符合票据大写规范
- **工作日计算**：推算 N 个工作日、两日期工作日（含/不含端点）、日期差；支持自定义与清空节假日表
- **含税/不含税**：13/9/6/5/3/1% 快捷税率 + 任意小数，双向换算保证 `不含税 + 税额 = 含税`（另显 4 位高精度）
- **日期计算**：日期差 + 加减天/月/年（月末对齐）
- **汇率换算**：纯手动汇率双向换算（4 位小数），保存最近 20 条常用汇率

## 开发与自检

```bash
dotnet build src/MoneyCalc/MoneyCalc.csproj -c Release
dotnet test  src/MoneyCalc/MoneyCalc.Tests/MoneyCalc.Tests.csproj
dotnet publish src/MoneyCalc/MoneyCalc.csproj -c Release -r win-x64 \
  --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true

MoneyCalc.exe --demo   # 跑 4 条手算校验例，结果写 %APPDATA%\MoneyCalc\cli-result.txt
```

结构：`MoneyCalc.csproj`（WPF UI）、`MoneyCalc.Core/`（零第三方依赖纯计算）、`MoneyCalc.Tests/`（xUnit）。
注意：内置 2025–2026 法定节假日截止 2026-11，请按实际核对或编辑；汇率不联网抓取。

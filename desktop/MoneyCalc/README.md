# MoneyCalc（财务小算盘）

WPF 五合一本地财务计算器（人民币大写 / 工作日 / 含税换算 / 日期 / 手动汇率），不联网，数据存 `%APPDATA%\MoneyCalc\`。

- 结构：`MoneyCalc.csproj` + `MoneyCalc.Core/`（零第三方依赖）+ `MoneyCalc.Tests/`。
- 命令：`dotnet test desktop/MoneyCalc/MoneyCalc.Tests/MoneyCalc.Tests.csproj` ｜ `dotnet build desktop/MoneyCalc/MoneyCalc.csproj -c Release` ｜ `MoneyCalc.exe --demo`。

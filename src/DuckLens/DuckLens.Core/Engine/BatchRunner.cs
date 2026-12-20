using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;

namespace DuckLens.Core.Engine
{
    /// <summary>批跑模式的一条输入文件（可显式指定别名，如 t1=data.xlsx）。</summary>
    public sealed class BatchInput
    {
        public string Path { get; set; } = string.Empty;
        public string Alias { get; set; }
    }

    /// <summary>批跑模式参数（DuckLens.exe --sql query.sql --input a.xlsx --out diff.csv）。</summary>
    public sealed class BatchOptions
    {
        public string SqlPath { get; set; } = string.Empty;
        public List<BatchInput> Inputs { get; set; } = new List<BatchInput>();
        public string OutputPath { get; set; } = string.Empty;
        public string SheetName { get; set; }
        public string EncodingName { get; set; } = "auto";
        public bool AllText { get; set; } = true;
    }

    /// <summary>批跑执行结果。</summary>
    public sealed class BatchResult
    {
        public string OutputPath { get; set; } = string.Empty;
        public long Rows { get; set; }
        public TimeSpan Elapsed { get; set; }
        public List<string> Aliases { get; set; } = new List<string>();
        public List<string> Warnings { get; set; } = new List<string>();
    }

    /// <summary>
    /// DuckLens 命令行批跑核心：挂接一个或多个本地数据文件 → 执行 SQL 文件 → 流式导出 CSV/XLSX。
    /// 与 GUI 共用同一套 DuckSession / QueryRunner / 导出器；源文件严格只读、纯离线。
    /// </summary>
    public static class BatchRunner
    {
        public const string Usage =
            "用法：DuckLens.exe --sql <query.sql> --input <文件> [--input <别名=文件> ...] --out <结果.csv|结果.xlsx> [选项]\n" +
            "\n" +
            "选项：\n" +
            "  --sql <文件>          要执行的 UTF-8 SQL 文件（最后一条语句须为 SELECT/WITH 等结果集查询）\n" +
            "  --input <文件>        挂接的本地数据文件（csv/tsv/xlsx/xlsm/parquet/json/jsonl），可重复多次\n" +
            "                        支持写别名：--input t1=a.xlsx（默认依次分配 t1、t2…）\n" +
            "  --out <文件>          导出路径：.csv（UTF-8 BOM，默认防公式注入）或 .xlsx；已存在则覆盖\n" +
            "  --sheet <名称>        挂接 Excel 时指定工作表名（默认首个工作表）\n" +
            "  --encoding <名称>     挂接 CSV/TSV 时指定编码（auto / utf-8 / gb18030 / utf-16le 等）\n" +
            "  --infer-types         关闭默认「全文本读」（默认全文本，保护前导零与长单号）\n" +
            "  --all-text            显式开启「全文本读」（默认即开启）\n" +
            "  --help                显示本帮助\n" +
            "\n" +
            "示例：\n" +
            "  DuckLens.exe --sql diff.sql --input a.xlsx --input b.xlsx --out diff.csv\n" +
            "  DuckLens.exe --sql chk.sql --input t1=sales.csv --input t2=map.xlsx --sheet 映射 --out out.xlsx\n" +
            "退出码：0 成功；1 执行失败；2 参数错误。";

        public static bool IsBatchInvocation(IReadOnlyList<string> args)
        {
            if (args == null) return false;
            foreach (string raw in args)
            {
                if (string.IsNullOrWhiteSpace(raw)) continue;
                string a = raw.Trim();
                if (a == "--help" || a == "-h" || a == "/?" || a == "--sql" || a.StartsWith("--sql=", StringComparison.OrdinalIgnoreCase)
                    || a == "--input" || a.StartsWith("--input=", StringComparison.OrdinalIgnoreCase)
                    || a == "--out" || a.StartsWith("--out=", StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        /// <summary>解析命令行参数；参数错误抛出 FriendlyException（中文说明 + 用法）。</summary>
        public static BatchOptions ParseArgs(IReadOnlyList<string> args)
        {
            var opt = new BatchOptions();
            var seenAliases = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int i = 0; i < args.Count; i++)
            {
                string raw = args[i];
                if (string.IsNullOrWhiteSpace(raw)) continue;

                string key = raw.Trim();
                string inlineValue = null;
                int eq = key.IndexOf('=');
                if (key.StartsWith("--", StringComparison.Ordinal) && eq > 2)
                {
                    inlineValue = key.Substring(eq + 1);
                    key = key.Substring(0, eq);
                }

                switch (key.ToLowerInvariant())
                {
                    case "--all-text":
                        if (inlineValue != null) throw UsageError("--all-text 是开关，不接受取值：" + raw);
                        opt.AllText = true;
                        break;
                    case "--infer-types":
                        if (inlineValue != null) throw UsageError("--infer-types 是开关，不接受取值：" + raw);
                        opt.AllText = false;
                        break;
                    case "--sql":
                        opt.SqlPath = TakeValue(args, ref i, key, inlineValue);
                        break;
                    case "--out":
                        opt.OutputPath = TakeValue(args, ref i, key, inlineValue);
                        break;
                    case "--sheet":
                        opt.SheetName = TakeValue(args, ref i, key, inlineValue);
                        break;
                    case "--encoding":
                        opt.EncodingName = TakeValue(args, ref i, key, inlineValue);
                        break;
                    case "--input":
                    {
                        string value = TakeValue(args, ref i, key, inlineValue);
                        BatchInput input = ParseInput(value);
                        if (!string.IsNullOrEmpty(input.Alias))
                        {
                            if (!SqlIdentifier.IsSafeAlias(input.Alias))
                                throw UsageError("--input 别名非法（只能为字母/下划线开头的字母数字下划线）：" + input.Alias);
                            if (!seenAliases.Add(input.Alias))
                                throw UsageError("--input 别名重复：" + input.Alias);
                        }
                        opt.Inputs.Add(input);
                        break;
                    }
                    default:
                        throw UsageError("未知参数：" + raw);
                }
            }

            if (string.IsNullOrWhiteSpace(opt.SqlPath))
                throw UsageError("缺少 --sql <query.sql>。");
            if (!File.Exists(opt.SqlPath))
                throw UsageError("SQL 文件不存在：" + opt.SqlPath);
            if (string.IsNullOrWhiteSpace(opt.OutputPath))
                throw UsageError("缺少 --out <结果.csv|结果.xlsx>。");

            string outExt = Path.GetExtension(opt.OutputPath).ToLowerInvariant();
            if (outExt != ".csv" && outExt != ".xlsx")
                throw UsageError("--out 仅支持 .csv 或 .xlsx 扩展名：" + opt.OutputPath);
            if (string.IsNullOrWhiteSpace(Path.GetFileNameWithoutExtension(opt.OutputPath)))
                throw UsageError("--out 文件名不能为空：" + opt.OutputPath);

            for (int i = 0; i < opt.Inputs.Count; i++)
            {
                var inp = opt.Inputs[i];
                if (string.IsNullOrWhiteSpace(inp.Path))
                    throw UsageError("--input 文件路径不能为空。");
                if (!File.Exists(inp.Path))
                    throw UsageError("--input 文件不存在：" + inp.Path);
                if (!FileLoader.IsSupportedExtension(inp.Path))
                    throw UsageError("--input 不支持的文件格式：" + inp.Path);
            }

            if (string.IsNullOrWhiteSpace(opt.EncodingName)) opt.EncodingName = "auto";
            if (!string.IsNullOrWhiteSpace(opt.SheetName)) opt.SheetName = opt.SheetName.Trim();
            return opt;
        }

        private static BatchInput ParseInput(string value)
        {
            string text = (value ?? string.Empty).Trim();
            if (text.Length == 0) throw UsageError("--input 文件路径不能为空。");
            int eq = text.IndexOf('=');
            if (eq > 0)
            {
                string alias = text.Substring(0, eq).Trim();
                string path = text.Substring(eq + 1).Trim();
                // 仅当等号左侧像标识符时才当作“别名=路径”，避免误切含等号的路径
                if (alias.Length > 0 && SqlIdentifier.IsSafeAlias(alias) && path.Length > 0)
                    return new BatchInput { Alias = alias, Path = path };
            }
            return new BatchInput { Path = text };
        }

        private static string TakeValue(IReadOnlyList<string> args, ref int index, string key, string inlineValue)
        {
            if (inlineValue != null)
            {
                if (inlineValue.Length == 0) throw UsageError(key + " 缺少取值。");
                return inlineValue;
            }
            if (index + 1 >= args.Count) throw UsageError(key + " 缺少取值。");
            index++;
            string value = args[index];
            if (string.IsNullOrWhiteSpace(value)) throw UsageError(key + " 缺少取值。");
            return value;
        }

        private static FriendlyException UsageError(string message) => new FriendlyException(message + "\n\n" + Usage);

        /// <summary>执行批跑：不依赖 WPF，可供测试与 CLI 直接调用。</summary>
        public static BatchResult Run(
            BatchOptions options,
            string tempDir,
            CancellationToken ct = default,
            Action<long> onProgress = null)
        {
            if (options == null) throw new ArgumentNullException(nameof(options));

            var sw = Stopwatch.StartNew();
            var result = new BatchResult { OutputPath = options.OutputPath };

            string sql;
            try
            {
                sql = File.ReadAllText(options.SqlPath, new UTF8Encoding(false));
            }
            catch (Exception ex)
            {
                throw new FriendlyException("无法读取 SQL 文件：" + ex.Message);
            }
            if (string.IsNullOrWhiteSpace(sql))
                throw new FriendlyException("SQL 文件为空：" + options.SqlPath);

            string temp = string.IsNullOrWhiteSpace(tempDir)
                ? Path.Combine(Path.GetTempPath(), "DuckLensBatch_" + Guid.NewGuid().ToString("N"))
                : tempDir;
            bool ownTemp = string.IsNullOrWhiteSpace(tempDir);
            try
            {
                Directory.CreateDirectory(temp);

                using (var session = new DuckSession(temp))
                {
                    // 预先收集显式别名，避免前面的无别名输入自动占用了后面显式指定的别名
                    var reservedExplicit = new HashSet<string>(
                        options.Inputs.Where(i => !string.IsNullOrWhiteSpace(i.Alias)).Select(i => i.Alias.Trim()),
                        StringComparer.OrdinalIgnoreCase);
                    foreach (var input in options.Inputs)
                    {
                        ct.ThrowIfCancellationRequested();
                        var attachOpt = new AttachOptions
                        {
                            AllText = options.AllText,
                            EncodingName = options.EncodingName,
                            SheetName = options.SheetName,
                            PreferredAlias = input.Alias
                        };
                        // 无别名的输入自动分配时，跳过其它输入已显式声明的别名，避免抢占后绑定到错误文件
                        AttachedTable table = session.AttachFile(input.Path, attachOpt, null, ct,
                            string.IsNullOrWhiteSpace(input.Alias) ? reservedExplicit : null);
                        result.Aliases.Add(table.Alias);
                        if (!string.IsNullOrWhiteSpace(table.Warning))
                            result.Warnings.Add($"{table.Alias}：{table.Warning}");
                    }

                    long lastRows = 0;
                    Action<long> progress = n =>
                    {
                        lastRows = n;
                        onProgress?.Invoke(n);
                    };

                    var runner = new QueryRunner(session);
                    string outExt = Path.GetExtension(options.OutputPath).ToLowerInvariant();
                    if (outExt == ".csv")
                    {
                        runner.ExportToCsv(sql, options.OutputPath, ensureUnique: false, shieldFormulas: true, onProgress: progress, ct: ct);
                    }
                    else if (outExt == ".xlsx")
                    {
                        runner.ExportToXlsx(sql, options.OutputPath, ensureUnique: false, sheetName: "查询结果", onProgress: progress, ct: ct);
                    }
                    else
                    {
                        throw new FriendlyException("--out 仅支持 .csv 或 .xlsx 扩展名：" + options.OutputPath);
                    }
                    result.Rows = lastRows;
                    result.OutputPath = options.OutputPath;
                }

                sw.Stop();
                result.Elapsed = sw.Elapsed;
                return result;
            }
            finally
            {
                if (ownTemp)
                {
                    try { if (Directory.Exists(temp)) Directory.Delete(temp, true); } catch { }
                }
            }
        }
    }
}

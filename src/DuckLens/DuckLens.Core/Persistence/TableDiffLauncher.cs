using System;
using System.Diagnostics;
using System.IO;

namespace DuckLens.Core.Persistence
{
    public sealed class RelayResult
    {
        public bool Launched { get; set; }
        public string ExportedCsvPath { get; set; } = string.Empty;
        public string TableDiffExecutable { get; set; } = string.Empty;
        public string Message { get; set; } = string.Empty;
    }

    /// <summary>
    /// 与 TableDiff 的松耦合进程接力：绝不跨工具 ProjectReference，
    /// 仅通过临时 UTF-8 BOM CSV + 可选 exe 路径拉起进程。
    /// </summary>
    public static class TableDiffLauncher
    {
        public static string FindExecutable(string configuredPath)
        {
            if (!string.IsNullOrWhiteSpace(configuredPath)
                && File.Exists(configuredPath)
                && string.Equals(Path.GetFileName(configuredPath), "TableDiff.exe", StringComparison.OrdinalIgnoreCase))
                return configuredPath;

            // 同目录查找（常见：都编译到桌面或同一发布目录）
            string[] searchDirs =
            {
                AppContext.BaseDirectory,
                Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory)
            };

            foreach (var dir in searchDirs)
            {
                if (string.IsNullOrWhiteSpace(dir) || !Directory.Exists(dir)) continue;

                // 只接受精确的 TableDiff.exe，避免误选 TableDiff.Tests.exe 等测试/辅助程序
                string exact = Path.Combine(dir, "TableDiff.exe");
                if (File.Exists(exact)) return exact;
            }

            return null;
        }

        public static RelayResult Launch(string csvPath, string configuredExePath)
        {
            var result = new RelayResult
            {
                ExportedCsvPath = csvPath ?? string.Empty
            };

            if (string.IsNullOrWhiteSpace(csvPath) || !File.Exists(csvPath))
            {
                result.Message = "临时导出文件不存在，无法接力 TableDiff。";
                return result;
            }

            string exe = FindExecutable(configuredExePath);
            if (string.IsNullOrEmpty(exe))
            {
                result.Message = "已导出临时 CSV，但未找到 TableDiff.exe（可在设置中指定路径）。\n路径已复制：" + csvPath;
                return result;
            }

            result.TableDiffExecutable = exe;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = exe,
                    Arguments = "\"" + csvPath + "\"",
                    UseShellExecute = true
                };
                using (Process.Start(psi)) { }
                result.Launched = true;
                result.Message = "已导出并唤起 TableDiff。\n临时文件：" + csvPath + "\n（若 TableDiff 未自动填入路径，可直接拖入或粘贴）";
            }
            catch (Exception ex)
            {
                result.Launched = false;
                result.Message = "已导出临时 CSV，但启动 TableDiff 失败：" + ex.Message;
            }
            return result;
        }
    }
}

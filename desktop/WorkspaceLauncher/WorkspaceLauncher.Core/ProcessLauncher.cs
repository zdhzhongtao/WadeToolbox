using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public interface IProcessRunner
    {
        void Start(ProcessStartInfo startInfo);
    }

    public sealed class SystemProcessRunner : IProcessRunner
    {
        public static readonly SystemProcessRunner Instance = new SystemProcessRunner();

        public void Start(ProcessStartInfo startInfo)
        {
            using (Process.Start(startInfo)) { }
        }
    }

    public interface IEdgeLocator
    {
        string FindEdgeExecutable();
        bool ProfileDirectoryExists(string profileDirectory);
    }

    public sealed class WindowsEdgeLocator : IEdgeLocator
    {
        private readonly string _overrideEdgePath;
        private readonly string _userDataDir;
        private readonly IFileSystemProbe _fs;

        public WindowsEdgeLocator(string overrideEdgePath = null, string userDataDir = null, IFileSystemProbe fs = null)
        {
            _overrideEdgePath = overrideEdgePath;
            _userDataDir = string.IsNullOrWhiteSpace(userDataDir)
                ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "Edge", "User Data")
                : userDataDir;
            _fs = fs ?? SystemFileSystemProbe.Instance;
        }

        public string FindEdgeExecutable()
        {
            if (!string.IsNullOrWhiteSpace(_overrideEdgePath) && _fs.FileExists(_overrideEdgePath))
                return _overrideEdgePath;

            string[] candidates =
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Microsoft", "Edge", "Application", "msedge.exe")
            };

            foreach (string path in candidates)
            {
                if (!string.IsNullOrWhiteSpace(path) && _fs.FileExists(path))
                    return path;
            }

            return null;
        }

        public bool ProfileDirectoryExists(string profileDirectory)
        {
            if (!ConfigValidator.IsSafeProfileDirectoryName(profileDirectory)) return false;
            string full = Path.Combine(_userDataDir, profileDirectory.Trim());
            return _fs.DirectoryExists(full);
        }
    }

    /// <summary>
    /// 唯一接触外部进程的模块。
    /// 严格按 ActionType 白名单执行，参数使用 ProcessStartInfo.ArgumentList 传递，禁止拼接命令字符串走 shell。
    /// 生产入口即使在 Core 层也要求显式传 prodConfirmed=true，形成纵深防御。
    /// </summary>
    public sealed class ProcessLauncher
    {
        private readonly IProcessRunner _runner;
        private readonly IFileSystemProbe _fs;
        private readonly IEdgeLocator _edgeLocator;
        private readonly string _mdViewerPath;

        public ProcessLauncher(
            IProcessRunner runner = null,
            IFileSystemProbe fs = null,
            IEdgeLocator edgeLocator = null,
            string mdViewerPath = null)
        {
            _runner = runner ?? SystemProcessRunner.Instance;
            _fs = fs ?? SystemFileSystemProbe.Instance;
            _edgeLocator = edgeLocator ?? new WindowsEdgeLocator(fs: _fs);
            _mdViewerPath = mdViewerPath ?? string.Empty;
        }

        public ActionExecutionResult Launch(LauncherAction action, bool prodConfirmed = false)
        {
            if (action == null)
                return ActionExecutionResult.Fail(null, "动作为空。");

            if ((action.Type == ActionType.ProdUrl || action.IsProduction) && !prodConfirmed)
            {
                return ActionExecutionResult.Fail(action, "生产环境入口必须经过二次确认后才能打开（已拦截）。");
            }

            try
            {
                switch (action.Type)
                {
                    case ActionType.TestUrl:
                    case ActionType.ProdUrl:
                        return LaunchUrl(action);

                    case ActionType.Folder:
                        return LaunchFolder(action);

                    case ActionType.Tool:
                        return LaunchTool(action);

                    case ActionType.ObsidianNote:
                        return LaunchObsidianNote(action);

                    case ActionType.FileNote:
                        return LaunchFileNote(action);

                    default:
                        return ActionExecutionResult.Fail(action, $"不支持的动作类型：{action.Type}");
                }
            }
            catch (Exception ex)
            {
                return ActionExecutionResult.Fail(action, "启动失败：" + ex.Message, ex.ToString());
            }
        }

        private ActionExecutionResult LaunchUrl(LauncherAction action)
        {
            if (!ConfigValidator.TryValidateHttpUrl(action.Target, out Uri uri, out string urlErr))
                return ActionExecutionResult.Fail(action, urlErr);

            string profile = action.ProfileDirectory?.Trim() ?? string.Empty;
            if (!string.IsNullOrEmpty(profile))
            {
                if (!ConfigValidator.IsSafeProfileDirectoryName(profile))
                    return ActionExecutionResult.Fail(action, $"Edge Profile 目录名非法：{profile}");

                string edgeExe = _edgeLocator.FindEdgeExecutable();
                if (string.IsNullOrEmpty(edgeExe))
                    return ActionExecutionResult.Fail(action, "未找到 Microsoft Edge 可执行文件（已中止，未回退到默认浏览器）。");

                if (!_edgeLocator.ProfileDirectoryExists(profile))
                    return ActionExecutionResult.Fail(action, $"Edge Profile 不存在：{profile}（已中止，未回退到默认浏览器）。");

                var psi = new ProcessStartInfo
                {
                    FileName = edgeExe,
                    UseShellExecute = false
                };
                psi.ArgumentList.Add("--profile-directory=" + profile);
                psi.ArgumentList.Add(uri.AbsoluteUri);
                _runner.Start(psi);

                return ActionExecutionResult.Ok(action, $"已在 Edge ({profile}) 打开");
            }

            var defaultPsi = new ProcessStartInfo
            {
                FileName = uri.AbsoluteUri,
                UseShellExecute = true
            };
            _runner.Start(defaultPsi);
            return ActionExecutionResult.Ok(action, "已用系统默认浏览器打开（未配置 Profile）");
        }

        private ActionExecutionResult LaunchFolder(LauncherAction action)
        {
            string path = action.Target?.Trim() ?? string.Empty;
            if (!ConfigValidator.IsAbsoluteLocalPath(path))
                return ActionExecutionResult.Fail(action, $"目录路径必须是绝对路径：{path}");

            if (!_fs.DirectoryExists(path))
                return ActionExecutionResult.Fail(action, $"目录不存在：{path}");

            string explorer = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
            var psi = new ProcessStartInfo
            {
                FileName = explorer,
                UseShellExecute = false
            };
            psi.ArgumentList.Add(path);
            _runner.Start(psi);
            return ActionExecutionResult.Ok(action, "已在资源管理器打开");
        }

        private ActionExecutionResult LaunchTool(LauncherAction action)
        {
            string exe = action.Target?.Trim() ?? string.Empty;
            if (!ConfigValidator.IsAbsoluteLocalPath(exe))
                return ActionExecutionResult.Fail(action, $"程序路径必须是绝对路径：{exe}");

            if (!ConfigValidator.IsAllowedToolExtension(exe))
                return ActionExecutionResult.Fail(action, $"为安全起见，工具仅允许 .exe / .com / .lnk，不支持 .bat / .cmd 等脚本包装：{exe}");

            if (!_fs.FileExists(exe))
                return ActionExecutionResult.Fail(action, $"程序不存在：{exe}");

            // .lnk 快捷方式无法通过 CreateProcess 直接执行，必须走 ShellExecute；其余程序仍用 ArgumentList 参数数组
            if (string.Equals(Path.GetExtension(exe), ".lnk", StringComparison.OrdinalIgnoreCase))
            {
                if (action.Arguments != null && action.Arguments.Any(a => !string.IsNullOrEmpty(a)))
                {
                    // 快捷方式不支持安全传参，拒绝带参启动以免拼接命令字符串
                    return ActionExecutionResult.Fail(action, ".lnk 快捷方式不支持附加参数，请改用 .exe 或清空参数。");
                }
                var lnkPsi = new ProcessStartInfo
                {
                    FileName = exe,
                    UseShellExecute = true
                };
                _runner.Start(lnkPsi);
                return ActionExecutionResult.Ok(action, "已启动快捷方式");
            }

            var psi = new ProcessStartInfo
            {
                FileName = exe,
                UseShellExecute = false
            };

            string workDir = Path.GetDirectoryName(exe);
            if (!string.IsNullOrEmpty(workDir) && _fs.DirectoryExists(workDir))
                psi.WorkingDirectory = workDir;

            if (action.Arguments != null)
            {
                foreach (string arg in action.Arguments)
                {
                    if (arg == null) continue;
                    if (arg.IndexOf('\0') >= 0)
                        return ActionExecutionResult.Fail(action, "工具参数包含非法空字符。");
                    psi.ArgumentList.Add(arg);
                }
            }

            _runner.Start(psi);
            return ActionExecutionResult.Ok(action, "已启动程序");
        }

        private ActionExecutionResult LaunchObsidianNote(LauncherAction action)
        {
            string target = action.Target?.Trim() ?? string.Empty;
            if (!Uri.TryCreate(target, UriKind.Absolute, out Uri uri)
                || !string.Equals(uri.Scheme, "obsidian", StringComparison.OrdinalIgnoreCase))
            {
                return ActionExecutionResult.Fail(action, $"Obsidian URI 无效：{target}");
            }

            var psi = new ProcessStartInfo
            {
                FileName = uri.AbsoluteUri,
                UseShellExecute = true
            };
            _runner.Start(psi);
            return ActionExecutionResult.Ok(action, "已调用 Obsidian 打开笔记");
        }

        private ActionExecutionResult LaunchFileNote(LauncherAction action)
        {
            string path = action.Target?.Trim() ?? string.Empty;
            if (!ConfigValidator.IsAbsoluteLocalPath(path))
                return ActionExecutionResult.Fail(action, $"笔记路径必须是绝对路径：{path}");

            if (!_fs.FileExists(path))
                return ActionExecutionResult.Fail(action, $"笔记文件不存在：{path}");

            string ext = Path.GetExtension(path);
            bool isMarkdown = string.Equals(ext, ".md", StringComparison.OrdinalIgnoreCase)
                || string.Equals(ext, ".markdown", StringComparison.OrdinalIgnoreCase);

            if (isMarkdown && !string.IsNullOrWhiteSpace(_mdViewerPath) && _fs.FileExists(_mdViewerPath))
            {
                // 配置的 MdViewer 路径同样要求绝对本机路径与 .exe 扩展名，防止把任意路径交给 CreateProcess
                if (!ConfigValidator.IsAbsoluteLocalPath(_mdViewerPath)
                    || !string.Equals(Path.GetExtension(_mdViewerPath), ".exe", StringComparison.OrdinalIgnoreCase))
                {
                    return ActionExecutionResult.Fail(action, $"配置的 MdViewer 路径不是有效的本机 .exe 绝对路径：{_mdViewerPath}");
                }
                var viewerPsi = new ProcessStartInfo
                {
                    FileName = _mdViewerPath,
                    UseShellExecute = false
                };
                viewerPsi.ArgumentList.Add(path);
                _runner.Start(viewerPsi);
                return ActionExecutionResult.Ok(action, "已用 MdViewer 打开笔记");
            }

            var defaultPsi = new ProcessStartInfo
            {
                FileName = path,
                UseShellExecute = true
            };
            _runner.Start(defaultPsi);
            return ActionExecutionResult.Ok(action, "已用默认程序打开笔记");
        }
    }
}

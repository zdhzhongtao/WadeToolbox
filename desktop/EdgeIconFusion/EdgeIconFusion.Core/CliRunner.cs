using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace EdgeIconFusion.Core
{
    public sealed class CliRunResult
    {
        public int ExitCode { get; set; }
        public string Message { get; set; } = string.Empty;
    }

    /// <summary>无界面命令行执行器（供 exe 参数模式与自动化调用）。</summary>
    public static class CliRunner
    {
        public static CliRunResult Run(CommandLineOptions options, string userDataDirOverride = null, string backupRootOverride = null)
        {
            if (options == null) return Fail("参数为空。");
            try
            {
                if (options.ListProfiles)
                {
                    string userDataDir = ResolveUserDataDir(options, userDataDirOverride);
                    IReadOnlyList<EdgeProfile> profiles = EdgeProfileService.ReadProfiles(out string warning, userDataDir);
                    var sb = new StringBuilder();
                    foreach (EdgeProfile p in profiles)
                    {
                        sb.Append(p.DirectoryName).Append('\t').Append(p.DisplayName).Append('\t')
                          .Append(p.IconExists ? "has-icon" : "no-icon").AppendLine();
                    }
                    if (!string.IsNullOrWhiteSpace(warning)) sb.AppendLine(warning);
                    return new CliRunResult { ExitCode = 0, Message = sb.ToString().TrimEnd() };
                }

                if (!options.IsHeadless)
                    return Fail("缺少参数：无界面模式需要 --input 配合 --output 或 --apply。使用 --help 查看用法。");

                using (LoadedIcon icon = IconImageLoader.Load(options.InputPath))
                {
                    IconRenderOptions renderOptions = options.ToRenderOptions();
                    byte[] ico = EdgeIconComposer.BuildIco(icon, renderOptions);
                    var messages = new List<string>();

                    if (!string.IsNullOrWhiteSpace(options.OutputPath))
                    {
                        string outPath = Path.GetFullPath(options.OutputPath);
                        string outDir = Path.GetDirectoryName(outPath);
                        if (!string.IsNullOrEmpty(outDir)) Directory.CreateDirectory(outDir);
                        string tmp = outPath + ".tmp-" + Guid.NewGuid().ToString("N");
                        try
                        {
                            File.WriteAllBytes(tmp, ico);
                            File.Move(tmp, outPath, true);
                        }
                        catch
                        {
                            try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                            throw;
                        }
                        messages.Add("已生成 ICO：" + outPath);
                    }

                    if (options.Apply)
                    {
                        if (string.IsNullOrWhiteSpace(options.ProfileDirectory))
                            return Fail("使用 --apply 时必须提供 --profile <Profile 目录名或路径>。");
                        string userDataDir = ResolveUserDataDir(options, userDataDirOverride);
                        string profileDir;
                        string profileName;
                        if (Path.IsPathRooted(options.ProfileDirectory))
                        {
                            profileDir = options.ProfileDirectory.Trim();
                            profileName = Path.GetFileName(profileDir.TrimEnd('\\', '/'));
                        }
                        else
                        {
                            profileName = options.ProfileDirectory.Trim();
                            if (!EdgeProfileService.IsSafeProfileDirectoryName(profileName))
                                return Fail("Profile 目录名非法：" + profileName);
                            profileDir = Path.Combine(userDataDir, profileName);
                        }
                        if (!EdgeProfileService.IsSafeProfileDirectoryName(profileName))
                            return Fail("Profile 目录名非法：" + profileName);

                        byte[] picturePng = null;
                        if (options.OverwriteProfilePicturePng)
                            picturePng = EdgeIconComposer.RenderPng(icon, 640, renderOptions);
                        string backupRoot = backupRootOverride ?? EdgeProfileService.DefaultBackupRoot;
                        ApplyIconResult res = EdgeProfileService.ApplyToProfile(ico, Path.GetDirectoryName(profileDir) ?? userDataDir, profileName, picturePng, backupRoot);
                        messages.Add(res.Message + " " + res.TargetPath
                            + (string.IsNullOrEmpty(res.BackupPath) ? string.Empty : "（备份：" + res.BackupPath + "）"));
                    }

                    return new CliRunResult { ExitCode = 0, Message = string.Join(Environment.NewLine, messages) };
                }
            }
            catch (IconFusionException ex)
            {
                return Fail(ex.Message);
            }
            catch (Exception ex)
            {
                return Fail("处理失败：" + ex.Message);
            }
        }

        private static string ResolveUserDataDir(CommandLineOptions options, string userDataDirOverride)
        {
            if (!string.IsNullOrWhiteSpace(options.UserDataDir)) return options.UserDataDir;
            if (!string.IsNullOrWhiteSpace(userDataDirOverride)) return userDataDirOverride;
            return EdgeProfileService.DefaultUserDataDir;
        }

        private static CliRunResult Fail(string message)
        {
            return new CliRunResult { ExitCode = 1, Message = message ?? string.Empty };
        }
    }
}

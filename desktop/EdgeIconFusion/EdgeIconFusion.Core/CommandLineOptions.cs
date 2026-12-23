using System;
using System.Globalization;
using System.Text;

namespace EdgeIconFusion.Core
{
    /// <summary>命令行参数（GUI 预选与无界面生成/替换共用）。</summary>
    public sealed class CommandLineOptions
    {
        public string InputPath { get; set; } = string.Empty;
        public string OutputPath { get; set; } = string.Empty;
        public string ProfileDirectory { get; set; } = string.Empty;
        public string ProjectName { get; set; } = string.Empty;
        public string UserDataDir { get; set; } = string.Empty;
        public bool Apply { get; set; }
        public bool ListProfiles { get; set; }
        public bool Help { get; set; }
        public bool UsePlate { get; set; } = true;
        public bool TrimTransparent { get; set; } = true;
        public double BadgeScale { get; set; } = 0.5;
        public bool OverwriteProfilePicturePng { get; set; }

        /// <summary>提供 --output / --apply，或提供 --list-profiles 时进入无界面模式，直接执行并退出。</summary>
        public bool IsHeadless => Apply
            || !string.IsNullOrWhiteSpace(OutputPath)
            || (!string.IsNullOrWhiteSpace(InputPath) && ListProfiles);

        public IconRenderOptions ToRenderOptions()
        {
            return new IconRenderOptions
            {
                UsePlate = UsePlate,
                TrimTransparent = TrimTransparent,
                BadgeScale = IconFusionSettingsStore.NormalizeScale(BadgeScale)
            };
        }

        public static CommandLineOptions Parse(string[] args)
        {
            var o = new CommandLineOptions();
            if (args == null) return o;
            for (int i = 0; i < args.Length; i++)
            {
                string raw = args[i] ?? string.Empty;
                if (raw.Length == 0) continue;
                string key = raw;
                string inlineValue = null;
                int eq = raw.IndexOf('=');
                if (raw.StartsWith("--", StringComparison.Ordinal) && eq > 2)
                {
                    key = raw.Substring(0, eq);
                    inlineValue = raw.Substring(eq + 1);
                }

                switch (key.ToLowerInvariant())
                {
                    case "--input":
                    case "-i":
                        o.InputPath = inlineValue ?? NextValue(args, ref i);
                        break;
                    case "--output":
                    case "-o":
                        o.OutputPath = inlineValue ?? NextValue(args, ref i);
                        break;
                    case "--profile":
                        o.ProfileDirectory = inlineValue ?? NextValue(args, ref i);
                        break;
                    case "--project-name":
                        o.ProjectName = inlineValue ?? NextValue(args, ref i);
                        break;
                    case "--user-data-dir":
                        o.UserDataDir = inlineValue ?? NextValue(args, ref i);
                        break;
                    case "--scale":
                        {
                            string sv = inlineValue ?? NextValue(args, ref i);
                            if (double.TryParse(sv, NumberStyles.Float, CultureInfo.InvariantCulture, out double d))
                            {
                                if (d > 1.0) d /= 100.0;
                                o.BadgeScale = IconFusionSettingsStore.NormalizeScale(d);
                            }
                            break;
                        }
                    case "--apply":
                        o.Apply = true;
                        break;
                    case "--overwrite-picture":
                        o.OverwriteProfilePicturePng = true;
                        break;
                    case "--no-plate":
                        o.UsePlate = false;
                        break;
                    case "--no-trim":
                        o.TrimTransparent = false;
                        break;
                    case "--list-profiles":
                        o.ListProfiles = true;
                        break;
                    case "--help":
                    case "-h":
                    case "/?":
                        o.Help = true;
                        break;
                    default:
                        if (!raw.StartsWith("-", StringComparison.Ordinal) && string.IsNullOrWhiteSpace(o.InputPath))
                            o.InputPath = raw;
                        break;
                }
            }
            return o;
        }

        private static string NextValue(string[] args, ref int index)
        {
            if (index + 1 < args.Length)
            {
                index++;
                return args[index] ?? string.Empty;
            }
            return string.Empty;
        }

        public const string HelpText =
            "Edge 图标融合（EdgeIconFusion）\n" +
            "\n" +
            "用法：\n" +
            "  EdgeIconFusion.exe                                   打开界面\n" +
            "  EdgeIconFusion.exe --profile \"Profile 1\"            打开界面并预选 Edge Profile\n" +
            "  EdgeIconFusion.exe --input <图标> --output <x.ico>    无界面生成多尺寸 ICO\n" +
            "  EdgeIconFusion.exe --input <图标> --profile <目录名> --apply\n" +
            "                                                       无界面生成并替换 Edge Profile.ico（自动备份）\n" +
            "  EdgeIconFusion.exe --list-profiles                   列出本机 Edge Profile\n" +
            "\n" +
            "选项：\n" +
            "  --scale <25-75>       角标占画布比例（默认 50）\n" +
            "  --no-plate            不使用白色圆角底板（直接叠加）\n" +
            "  --no-trim             不裁掉源图标透明边距\n" +
            "  --overwrite-picture   同时替换 Edge Profile Picture.png（若存在）\n" +
            "  --user-data-dir <目录> 指定 Edge User Data 目录（默认本机 Edge）\n";
    }
}

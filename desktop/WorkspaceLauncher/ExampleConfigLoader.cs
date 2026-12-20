using System;
using System.IO;
using System.Reflection;
using System.Text;

namespace WorkspaceLauncher
{
    /// <summary>
    /// 读取随单文件 exe 内嵌的脱敏示例配置（projects.example.json）。
    /// </summary>
    public static class ExampleConfigLoader
    {
        private const string ResourceName = "WorkspaceLauncher.projects.example.json";

        public static string LoadExampleJson()
        {
            Assembly asm = typeof(ExampleConfigLoader).Assembly;
            using (Stream stream = asm.GetManifestResourceStream(ResourceName))
            {
                if (stream == null)
                    throw new InvalidOperationException("未找到内嵌示例资源：" + ResourceName);
                using (var reader = new StreamReader(stream, Encoding.UTF8))
                {
                    return reader.ReadToEnd();
                }
            }
        }
    }
}

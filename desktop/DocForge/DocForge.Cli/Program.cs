using System;
using System.Text;

namespace DocForge.Cli
{
    /// <summary>
    /// DocForge 控制台入口：拥有真正的 Console 子系统，shell / 脚本可直接获取退出码（0 成功、1 执行失败、2 门禁阻断）。
    /// </summary>
    public static class Program
    {
        [STAThread]
        public static int Main(string[] args)
        {
            try
            {
                var utf8NoBom = new UTF8Encoding(false);
                Console.OutputEncoding = utf8NoBom;
                if (Console.IsOutputRedirected)
                    Console.SetOut(new System.IO.StreamWriter(Console.OpenStandardOutput(), utf8NoBom) { AutoFlush = true });
                if (Console.IsErrorRedirected)
                    Console.SetError(new System.IO.StreamWriter(Console.OpenStandardError(), utf8NoBom) { AutoFlush = true });
            }
            catch
            {
                // 无控制台句柄时忽略编码设置，不影响 CLI 逻辑
            }

            return CliRunner.Run(args);
        }
    }
}

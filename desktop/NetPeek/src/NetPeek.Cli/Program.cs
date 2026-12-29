using System.Text;
using NetPeek.Cli;

Console.OutputEncoding = Encoding.UTF8;
return await CliRunner.RunAsync(args, Console.Out, Console.Error).ConfigureAwait(false);

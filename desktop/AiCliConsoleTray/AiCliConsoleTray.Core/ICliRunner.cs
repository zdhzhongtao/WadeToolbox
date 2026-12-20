using System.Collections.Generic;

namespace AiCliConsoleTray.Core
{
    public interface ICliRunner
    {
        CliResult Run(IReadOnlyList<string> arguments, int timeoutMs = 20000);
    }
}

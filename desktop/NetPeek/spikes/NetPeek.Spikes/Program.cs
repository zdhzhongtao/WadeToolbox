using System.Runtime.InteropServices;

namespace NetPeek.Spikes;

internal static class Program
{
    public static async Task<int> Main(string[] args)
    {
        Console.WriteLine("=== NetPeek Task 0 Technical Verification Spikes ===");
        Console.WriteLine($"OS: {RuntimeInformation.OSDescription} ({RuntimeInformation.OSArchitecture})");
        Console.WriteLine($"Runtime: {RuntimeInformation.FrameworkDescription}");
        Console.WriteLine($"CPU Logical Cores: {Environment.ProcessorCount}");
        var memInfo = GC.GetGCMemoryInfo();
        Console.WriteLine($"Total Available Memory: {memInfo.TotalAvailableMemoryBytes / (1024.0 * 1024 * 1024):F2} GB");
        Console.WriteLine($"Build Config: {(IsReleaseBuild() ? "Release" : "Debug")}");
        Console.WriteLine();

        var mode = args.Length > 0 ? args[0].ToLowerInvariant() : "all";
        var exitCode = 0;

        try
        {
            if (mode is "all" or "netmodule")
            {
                await NetModuleSpike.RunAsync();
                Console.WriteLine();
            }

            if (mode is "all" or "il")
            {
                await IlNormalizationSpike.RunAsync();
                Console.WriteLine();
            }

            if (mode is "all" or "perf")
            {
                await PerfBenchmarkSpike.RunAsync();
                Console.WriteLine();
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"SPIKE FAILED: {ex}");
            exitCode = 1;
        }

        return exitCode;
    }

    private static bool IsReleaseBuild()
    {
#if DEBUG
        return false;
#else
        return true;
#endif
    }
}

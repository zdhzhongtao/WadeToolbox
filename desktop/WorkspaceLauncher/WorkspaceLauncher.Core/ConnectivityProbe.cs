using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;
using WorkspaceLauncher.Core.Models;

namespace WorkspaceLauncher.Core
{
    public sealed class ConnectivityTarget
    {
        public string Host { get; set; } = string.Empty;
        public int Port { get; set; } = 443;
        public string Label { get; set; } = string.Empty;

        public string Key => Host.ToLowerInvariant() + ":" + Port;
    }

    public sealed class ConnectivityResult
    {
        public string Host { get; set; } = string.Empty;
        public int Port { get; set; } = 443;
        public bool DnsOk { get; set; }
        public IReadOnlyList<string> DnsAddresses { get; set; } = Array.Empty<string>();
        public bool TcpOk { get; set; }
        public string Error { get; set; } = string.Empty;
        public long ElapsedMs { get; set; }

        public string DnsSummary => DnsOk
            ? "DNS ✓ " + string.Join(", ", DnsAddresses)
            : "DNS ✗ " + Error;

        public string TcpSummary => DnsOk
            ? (TcpOk ? $"TCP {Port} ✓" : $"TCP {Port} ✗")
            : $"TCP {Port} -（DNS 未通过，未探测）";
    }

    /// <summary>
    /// 只读连通性探测：仅做 DNS 解析与 TCP 建连后立即关闭，不发送业务数据、不拨号、不保存凭据。
    /// </summary>
    public static class ConnectivityProbe
    {
        public static readonly TimeSpan DefaultTimeout = TimeSpan.FromSeconds(3);

        public static IReadOnlyList<ConnectivityTarget> ExtractTargets(ProjectConfig project)
        {
            var targets = new List<ConnectivityTarget>();
            if (project?.TestUrls == null) return targets;

            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (UrlEntry entry in project.TestUrls)
            {
                if (entry == null) continue;
                if (!ConfigValidator.TryValidateHttpUrl(entry.Url, out Uri uri, out _)) continue;
                int port = uri.Port > 0 ? uri.Port : (string.Equals(uri.Scheme, "https", StringComparison.OrdinalIgnoreCase) ? 443 : 80);
                string host = uri.Host;
                if (string.IsNullOrWhiteSpace(host)) continue;
                string key = host.ToLowerInvariant() + ":" + port;
                if (!seen.Add(key)) continue;
                targets.Add(new ConnectivityTarget
                {
                    Host = host,
                    Port = port,
                    Label = string.IsNullOrWhiteSpace(entry.Label) ? entry.Url : entry.Label
                });
            }
            return targets;
        }

        public static async Task<ConnectivityResult> ProbeAsync(
            string host,
            int port,
            TimeSpan? timeout = null,
            Func<string, CancellationToken, Task<IPAddress[]>> resolver = null,
            Func<string, int, TimeSpan, CancellationToken, Task> connector = null,
            CancellationToken cancellationToken = default)
        {
            var result = new ConnectivityResult
            {
                Host = host ?? string.Empty,
                Port = port > 0 ? port : 443
            };
            if (string.IsNullOrWhiteSpace(host))
            {
                result.Error = "主机名为空";
                return result;
            }

            TimeSpan effectiveTimeout = timeout.GetValueOrDefault(DefaultTimeout);
            if (effectiveTimeout <= TimeSpan.Zero) effectiveTimeout = DefaultTimeout;
            resolver = resolver ?? DefaultResolveAsync;
            connector = connector ?? DefaultTcpConnectAsync;

            var sw = Stopwatch.StartNew();
            try
            {
                // DNS 解析也套用同样的超时，避免 UI 长时间等待无响应解析器
                IPAddress[] addresses;
                using (var dnsCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken))
                {
                    dnsCts.CancelAfter(effectiveTimeout);
                    // WaitAsync 兜底：即使注入的解析器不响应取消令牌也能按时返回
                    addresses = await resolver(host, dnsCts.Token)
                        .WaitAsync(effectiveTimeout, cancellationToken)
                        .ConfigureAwait(false);
                }
                if (addresses == null || addresses.Length == 0)
                {
                    result.Error = "DNS 解析无结果";
                    sw.Stop();
                    result.ElapsedMs = sw.ElapsedMilliseconds;
                    return result;
                }
                result.DnsOk = true;
                result.DnsAddresses = addresses.Select(a => a.ToString()).Distinct().ToList();
            }
            catch (OperationCanceledException)
            {
                sw.Stop();
                result.ElapsedMs = sw.ElapsedMilliseconds;
                result.Error = "DNS 解析超时";
                return result;
            }
            catch (TimeoutException)
            {
                sw.Stop();
                result.ElapsedMs = sw.ElapsedMilliseconds;
                result.Error = "DNS 解析超时";
                return result;
            }
            catch (Exception ex)
            {
                sw.Stop();
                result.ElapsedMs = sw.ElapsedMilliseconds;
                result.Error = "DNS 解析失败：" + ex.Message;
                return result;
            }

            try
            {
                using (var cts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken))
                {
                    cts.CancelAfter(effectiveTimeout);
                    await connector(host, result.Port, effectiveTimeout, cts.Token).ConfigureAwait(false);
                }
                result.TcpOk = true;
            }
            catch (OperationCanceledException)
            {
                result.Error = $"TCP {result.Port} 连接超时（{effectiveTimeout.TotalSeconds:0.#} 秒）";
            }
            catch (Exception ex)
            {
                result.Error = $"TCP {result.Port} 连接失败：{ex.Message}";
            }
            finally
            {
                sw.Stop();
                result.ElapsedMs = sw.ElapsedMilliseconds;
            }

            return result;
        }

        private static async Task<IPAddress[]> DefaultResolveAsync(string host, CancellationToken ct)
        {
            return await Dns.GetHostAddressesAsync(host, ct).ConfigureAwait(false);
        }

        private static async Task DefaultTcpConnectAsync(string host, int port, TimeSpan timeout, CancellationToken ct)
        {
            using (var client = new TcpClient())
            {
                await client.ConnectAsync(host, port, ct).ConfigureAwait(false);
            }
        }
    }
}

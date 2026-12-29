using System;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Xml.Linq;

namespace MdViewer.Core
{
    /// <summary>一次「检查更新」的结果。</summary>
    public sealed class UpdateResult
    {
        /// <summary>出错时非空（网络不通、仓库没发版…），可直接显示给用户。</summary>
        public string Error { get; set; }

        public string Current { get; set; }
        public string Latest { get; set; }
        public string Tag { get; set; }
        public string Notes { get; set; }
        public string PageUrl { get; set; }
        public string AssetUrl { get; set; }
        public string AssetName { get; set; }
        public string Sha256Url { get; set; }
        public string InstallerAssetUrl { get; set; }
        public string InstallerAssetName { get; set; }
        public string InstallerSha256Url { get; set; }
        public long AssetSize { get; set; }
        public DateTimeOffset? PublishedAt { get; set; }

        public bool HasUpdate { get; set; }
        public bool CanDownload { get { return HasUpdate && (!string.IsNullOrEmpty(AssetUrl) || !string.IsNullOrEmpty(InstallerAssetUrl)); } }
    }

    /// <summary>
    /// 从 GitHub Releases 取最新版本。
    ///
    /// 本程序其它地方一律不联网，这里是唯一按需发请求的地方：只有用户点了
    /// 「检查更新」（或自己打开了启动时检查）才会调到这里。
    ///
    /// 全程只用一条固定地址：<c>https://github.com/{repo}/releases.atom</c>。
    /// 不碰 api.github.com —— 那个匿名配额按出口 IP 每小时只有 60 次，
    /// 公司、机房、共用代理的 IP 很容易一早就被用光；atom 走的是 github.com
    /// 网页边缘，不占这个额度，而且地址是拼出来的，没有「先问接口要地址」这一步。
    /// </summary>
    public static class UpdateChecker
    {
        /// <summary>从 tag 里抠版本号：mdviewer-v0.3.0 / v1.2 / 0.9.1-beta 都能认。</summary>
        private static readonly Regex VersionInTag = new Regex(
            @"(\d+(?:\.\d+){0,3})", RegexOptions.Compiled);

        /// <summary>预发布标记。RSS 里没有 prerelease 字段，只能按 tag 名排掉。</summary>
        private static readonly Regex Prerelease = new Regex(
            @"(?:^|[-_.])(alpha|beta|rc|pre|preview|dev|nightly|canary)(?:[-_.]|\d|$)",
            RegexOptions.IgnoreCase | RegexOptions.Compiled);

        public static bool TryParseVersion(string tag, out Version version)
        {
            version = null;
            if (string.IsNullOrWhiteSpace(tag)) return false;

            var match = VersionInTag.Match(tag);
            if (!match.Success) return false;

            string text = match.Groups[1].Value;
            int dots = text.Count('.');
            while (dots < 2)
            {
                text += ".0";
                dots++;
            }

            Version parsed;
            if (!Version.TryParse(text, out parsed)) return false;
            version = parsed;
            return true;
        }

        /// <summary>本地版本号 → Version。程序集版本可能是 0.3.0.0，取前三段比。</summary>
        public static Version ParseCurrent(string text)
        {
            Version parsed;
            if (!TryParseVersion(text, out parsed)) return new Version(0, 0, 0);
            return Normalize(parsed);
        }

        private static readonly Regex RepoPattern = new Regex(
            @"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", RegexOptions.Compiled);

        private static readonly HttpClient SharedAtomClient = CreateAtomClient();
        private static readonly HttpClient SharedDownloadClient = CreateDownloadClient();

        private static Version Normalize(Version version)
        {
            int major = Math.Max(0, version.Major);
            int minor = Math.Max(0, version.Minor);
            int build = Math.Max(0, version.Build);
            int rev = version.Revision;
            return rev > 0
                ? new Version(major, minor, build, rev)
                : new Version(major, minor, build);
        }

        /// <summary>latest 是否比 current 新（支持 3 段与 4 段版本号；0.3.0.0 视同 0.3.0）。</summary>
        public static bool IsNewer(Version latest, Version current)
        {
            if (latest == null || current == null) return false;
            Version a = Normalize(latest);
            Version b = Normalize(current);
            int aRev = a.Revision > 0 ? a.Revision : 0;
            int bRev = b.Revision > 0 ? b.Revision : 0;
            if (a.Major != b.Major) return a.Major > b.Major;
            if (a.Minor != b.Minor) return a.Minor > b.Minor;
            if (a.Build != b.Build) return a.Build > b.Build;
            return aRev > bRev;
        }

        /// <summary>
        /// 查 <paramref name="repo"/>（形如 owner/name）的最新 Release。
        /// 不抛异常：所有失败都塞进 <see cref="UpdateResult.Error"/>。
        /// </summary>
        public static async Task<UpdateResult> CheckAsync(string repo, string currentVersion,
            CancellationToken cancellationToken, string assetHint = "MdViewer")
        {
            var result = new UpdateResult { Current = currentVersion };

            string path = (repo ?? string.Empty).Trim().Trim('/');
            if (!RepoPattern.IsMatch(path))
            {
                result.Error = "仓库地址没配置好，格式应该是 用户名/仓库名。";
                return result;
            }

            // 不能改用 /releases/latest：本仓库多个工具共用，最新一次发布
            // 可能是别的工具的。atom 里能按 tag 前缀筛出本程序那几条，所以还是读它。
            string url = "https://github.com/" + path + "/releases.atom";

            try
            {
                using (var response = await SharedAtomClient.GetAsync(url, cancellationToken).ConfigureAwait(false))
                {
                    if (response.StatusCode == System.Net.HttpStatusCode.NotFound)
                    {
                        result.Error = "这个仓库还没有发布过 Release（或者仓库名不对）。";
                        return result;
                    }
                    if (!response.IsSuccessStatusCode)
                    {
                        result.Error = "GitHub 返回 " + (int)response.StatusCode + "，暂时查不了。";
                        return result;
                    }

                    string xml = await response.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);
                    return PickFromAtom(xml, path, currentVersion, assetHint);
                }
            }
            catch (OperationCanceledException)
            {
                result.Error = cancellationToken.IsCancellationRequested
                    ? "已取消检查更新。"
                    : "检查更新超时了，网络可能不太顺。";
            }
            catch (HttpRequestException ex)
            {
                result.Error = "连不上 GitHub：" + ex.Message;
            }
            catch (Exception ex)
            {
                result.Error = "检查更新失败：" + ex.Message;
            }

            return result;
        }

        /// <summary>
        /// 从 releases.atom 里挑本程序版本最高的那次发布。纯函数，不发请求。
        ///
        /// atom 只给 tag、时间、发布页地址，没有附件清单，所以下载地址按发布约定拼：
        /// <c>{repo}/releases/download/{tag}/{程序名}-{版本}-portable.exe</c>。
        /// 这个约定由 CI 保证（见 .github/workflows/ci-mdviewer.yml 的「整理产物文件名」），
        /// 拼出来的地址直接用，不需要再问一次接口。
        /// </summary>
        public static UpdateResult PickFromAtom(string atomXml, string repo, string currentVersion,
            string assetHint)
        {
            var failed = new UpdateResult { Current = currentVersion };
            Version current = ParseCurrent(currentVersion);

            XDocument document;
            try
            {
                var xmlSettings = new System.Xml.XmlReaderSettings
                {
                    DtdProcessing = System.Xml.DtdProcessing.Ignore,
                    XmlResolver = null
                };
                using (var reader = System.Xml.XmlReader.Create(new StringReader(atomXml ?? string.Empty), xmlSettings))
                    document = XDocument.Load(reader, LoadOptions.None);
            }
            catch (Exception)
            {
                failed.Error = "GitHub 返回的 RSS 解析不了（可能被网络中间层改了）。";
                return failed;
            }

            XNamespace atom = "http://www.w3.org/2005/Atom";
            XElement root = document.Root;
            if (root == null)
            {
                failed.Error = "GitHub 返回的 RSS 是空的。";
                return failed;
            }

            Version bestVersion = null;
            string bestTag = null;
            string bestVersionText = null;
            DateTimeOffset? bestPublished = null;

            foreach (XElement entry in root.Elements(atom + "entry"))
            {
                string title = ((string)entry.Element(atom + "title") ?? string.Empty).Trim();

                // title 一般就是 tag（CI 里 gh release create --title "$TAG"）；
                // 万一被改成人类可读的一句话，就退回 id 的末段。
                string tag = LooksLikeOurTag(title, assetHint)
                    ? title
                    : TagFromEntryId((string)entry.Element(atom + "id"));
                if (string.IsNullOrEmpty(tag)) continue;

                // 一个仓库挂着好几个工具的发布，只认标题里带本程序名的
                if (!string.IsNullOrEmpty(assetHint) &&
                    tag.IndexOf(assetHint, StringComparison.OrdinalIgnoreCase) < 0) continue;

                // 预发布不能当正式版：否则会去下载一个按正式版命名、实际不存在的附件
                if (Prerelease.IsMatch(tag)) continue;

                Version version;
                if (!TryParseVersion(tag, out version)) continue;
                version = Normalize(version);

                if (bestVersion != null && version <= bestVersion) continue;

                bestVersion = version;
                bestTag = tag;
                bestVersionText = VersionTextInTag(tag) ?? version.ToString();
                bestPublished = ReadEntryTime(entry, atom);
            }

            if (bestVersion == null)
            {
                failed.Error = "这个仓库里没找到本程序的发布（RSS 只列最近 10 次，可能被别的工具的发布挤出去了）。";
                return failed;
            }

            string repoPath = (repo ?? string.Empty).Trim().Trim('/');
            string assetName = string.IsNullOrEmpty(assetHint)
                ? null
                : assetHint + "-" + bestVersionText + "-portable.exe";
            string installerAssetName = string.IsNullOrEmpty(assetHint)
                ? null
                : assetHint + "-Setup-" + bestVersionText + ".exe";
            string encodedTag = Uri.EscapeDataString(bestTag ?? string.Empty);
            string baseDownload = "https://github.com/" + repoPath + "/releases/download/" + encodedTag + "/";
            string assetUrl = assetName == null ? null : baseDownload + Uri.EscapeDataString(assetName);
            string installerAssetUrl = installerAssetName == null ? null : baseDownload + Uri.EscapeDataString(installerAssetName);

            return new UpdateResult
            {
                Current = currentVersion,
                Tag = bestTag,
                Latest = bestVersion.ToString(),
                PageUrl = "https://github.com/" + repoPath + "/releases/tag/" + encodedTag,
                AssetName = assetName,
                AssetUrl = assetUrl,
                Sha256Url = assetUrl == null ? null : assetUrl + ".sha256",
                InstallerAssetName = installerAssetName,
                InstallerAssetUrl = installerAssetUrl,
                InstallerSha256Url = installerAssetUrl == null ? null : installerAssetUrl + ".sha256",
                PublishedAt = bestPublished,
                HasUpdate = IsNewer(bestVersion, current)
            };
        }

        /// <summary>tag 里的原始版本串（四段也保留），拼附件名要用它，不能用归一化后的三段。</summary>
        private static string VersionTextInTag(string tag)
        {
            Match match = VersionInTag.Match(tag ?? string.Empty);
            return match.Success ? match.Groups[1].Value : null;
        }

        /// <summary>这段文字像不像本程序的 tag：不能含空白、带程序名、带版本号。不像就当它是人类可读的标题。</summary>
        private static bool LooksLikeOurTag(string text, string assetHint)
        {
            if (string.IsNullOrWhiteSpace(text)) return false;
            for (int i = 0; i < text.Length; i++)
            {
                if (char.IsWhiteSpace(text[i])) return false;
            }
            if (!string.IsNullOrEmpty(assetHint) &&
                text.IndexOf(assetHint, StringComparison.OrdinalIgnoreCase) < 0) return false;

            Version ignored;
            return TryParseVersion(text, out ignored);
        }

        /// <summary>atom 的 id 形如 tag:github.com,2008:Repository/123/mdviewer-v0.5.1，末段就是 tag。</summary>
        private static string TagFromEntryId(string id)
        {
            if (string.IsNullOrWhiteSpace(id)) return null;
            int slash = id.LastIndexOf('/');
            return slash >= 0 && slash < id.Length - 1 ? id.Substring(slash + 1) : null;
        }

        private static DateTimeOffset? ReadEntryTime(XElement entry, XNamespace atom)
        {
            string text = (string)entry.Element(atom + "updated");
            DateTimeOffset parsed;
            if (!string.IsNullOrEmpty(text) &&
                DateTimeOffset.TryParse(text, CultureInfo.InvariantCulture,
                    DateTimeStyles.RoundtripKind, out parsed))
                return parsed;
            return null;
        }

        private static HttpClient CreateAtomClient()
        {
            var client = new HttpClient { Timeout = TimeSpan.FromSeconds(15) };
            client.DefaultRequestHeaders.UserAgent.Add(new ProductInfoHeaderValue("MdViewer", "1.0"));
            client.DefaultRequestHeaders.Accept.Add(new MediaTypeWithQualityHeaderValue("application/atom+xml"));
            return client;
        }

        private static HttpClient CreateDownloadClient()
        {
            var client = new HttpClient { Timeout = TimeSpan.FromMinutes(5) };
            client.DefaultRequestHeaders.UserAgent.Add(new ProductInfoHeaderValue("MdViewer", "1.0"));
            return client;
        }

        private static readonly Regex Sha256HexRegex = new Regex(
            @"^[0-9a-fA-F]{64}$", RegexOptions.Compiled);

        /// <summary>流式计算文件 SHA-256（小写 64 位十六进制）。</summary>
        public static string ComputeSha256Hex(string filePath)
        {
            using (var stream = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var sha = System.Security.Cryptography.SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(stream);
                return Convert.ToHexString(hash).ToLowerInvariant();
            }
        }

        /// <summary>
        /// 解析标准 sha256sum 文本（"<64hex>  <filename>" / "<64hex> *<filename>"）或纯 64 位 hex。
        /// </summary>
        public static bool TryParseSha256Text(string text, string expectedFileName, out string hex)
        {
            hex = null;
            if (string.IsNullOrWhiteSpace(text)) return false;

            string[] lines = text.Replace("\r\n", "\n").Split('\n');
            string fallback = null;
            foreach (string raw in lines)
            {
                string line = raw.Trim();
                if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal)) continue;

                if (Sha256HexRegex.IsMatch(line))
                {
                    if (fallback == null) fallback = line.ToLowerInvariant();
                    continue;
                }

                string[] parts = line.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length >= 2 && Sha256HexRegex.IsMatch(parts[0]))
                {
                    string candidateHex = parts[0].ToLowerInvariant();
                    string candidateName = parts[1].TrimStart('*');
                    if (string.IsNullOrEmpty(expectedFileName)
                        || string.Equals(Path.GetFileName(candidateName), Path.GetFileName(expectedFileName), StringComparison.OrdinalIgnoreCase))
                    {
                        hex = candidateHex;
                        return true;
                    }
                    if (fallback == null) fallback = candidateHex;
                }
            }

            if (fallback != null && string.IsNullOrEmpty(expectedFileName))
            {
                hex = fallback;
                return true;
            }
            // 单行纯 hex 也允许匹配指定文件名（如 foo.exe.sha256 只写了一串 hash）
            if (fallback != null && lines.Length <= 2)
            {
                hex = fallback;
                return true;
            }
            return false;
        }

        /// <summary>使用常量时间比对校验文件 SHA-256。</summary>
        public static bool VerifyFileSha256(string filePath, string expectedHex)
        {
            if (string.IsNullOrWhiteSpace(filePath) || !File.Exists(filePath)) return false;
            string expected = (expectedHex ?? string.Empty).Trim();
            if (!Sha256HexRegex.IsMatch(expected)) return false;
            try
            {
                string actual = ComputeSha256Hex(filePath);
                byte[] a = System.Text.Encoding.ASCII.GetBytes(actual.ToLowerInvariant());
                byte[] b = System.Text.Encoding.ASCII.GetBytes(expected.ToLowerInvariant());
                return System.Security.Cryptography.CryptographicOperations.FixedTimeEquals(a, b);
            }
            catch (Exception)
            {
                return false;
            }
        }

        /// <summary>拉取远端 .sha256 校验文件并解析；失败返回 null 并在 error 里给出说明。</summary>
        public static async Task<(string Hash, string Error)> FetchSha256Async(string sha256Url, string expectedFileName,
            CancellationToken cancellationToken)
        {
            if (string.IsNullOrWhiteSpace(sha256Url))
                return (null, "没有提供校验文件地址。");
            try
            {
                using (var response = await SharedAtomClient.GetAsync(sha256Url, cancellationToken).ConfigureAwait(false))
                {
                    if (!response.IsSuccessStatusCode)
                        return (null, "未找到校验文件（HTTP " + (int)response.StatusCode + "）。");
                    string text = await response.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);
                    if (TryParseSha256Text(text, expectedFileName, out string hex))
                        return (hex, null);
                    return (null, "校验文件格式无法识别。");
                }
            }
            catch (OperationCanceledException)
            {
                return (null, cancellationToken.IsCancellationRequested ? "已取消获取校验文件。" : "获取校验文件超时。");
            }
            catch (Exception ex)
            {
                return (null, "获取校验文件失败：" + ex.Message);
            }
        }

        /// <summary>下载新版本到本地文件（先落 .tmp，校验通过再原子改名）。返回 null 表示成功，否则是错误说明。</summary>
        public static Task<string> DownloadAsync(string url, string destPath,
            IProgress<double> progress, CancellationToken cancellationToken)
        {
            return DownloadAsync(url, destPath, progress, cancellationToken, null);
        }

        /// <summary>下载新版本并可选校验 SHA-256（若提供 expectedSha256，校验失败则删除 .tmp 并拒绝替换）。</summary>
        public static async Task<string> DownloadAsync(string url, string destPath,
            IProgress<double> progress, CancellationToken cancellationToken, string expectedSha256)
        {
            if (string.IsNullOrWhiteSpace(url)) return "没有可下载的地址。";
            if (string.IsNullOrWhiteSpace(destPath)) return "保存路径不能为空。";

            string tmpPath = destPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                string dir = Path.GetDirectoryName(destPath);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

                using (var response = await SharedDownloadClient.GetAsync(url, HttpCompletionOption.ResponseHeadersRead,
                           cancellationToken).ConfigureAwait(false))
                {
                    if (!response.IsSuccessStatusCode)
                        return "下载失败：HTTP " + (int)response.StatusCode;

                    long total = response.Content.Headers.ContentLength.HasValue
                        ? response.Content.Headers.ContentLength.Value
                        : -1;

                    using (var input = await response.Content.ReadAsStreamAsync(cancellationToken).ConfigureAwait(false))
                    using (var output = new FileStream(tmpPath, FileMode.Create, FileAccess.Write, FileShare.None))
                    {
                        var buffer = new byte[81920];
                        long done = 0;
                        int read;
                        while ((read = await input.ReadAsync(buffer, 0, buffer.Length, cancellationToken).ConfigureAwait(false)) > 0)
                        {
                            await output.WriteAsync(buffer, 0, read, cancellationToken).ConfigureAwait(false);
                            done += read;
                            if (progress != null && total > 0) progress.Report((double)done / total);
                        }
                    }
                }

                var info = new FileInfo(tmpPath);
                if (!info.Exists || info.Length < 64 * 1024)
                    return "下载下来的文件不对劲（太小），已放弃。";
                if (!LooksLikeExe(tmpPath))
                    return "下载下来的文件不是可执行程序，已放弃。";
                if (!string.IsNullOrWhiteSpace(expectedSha256) && !VerifyFileSha256(tmpPath, expectedSha256))
                    return "安装包 SHA-256 校验未通过（可能已损坏或被篡改），已放弃安装。";

                File.Move(tmpPath, destPath, true);
                return null;
            }
            catch (OperationCanceledException)
            {
                return cancellationToken.IsCancellationRequested ? "已取消下载。" : "下载超时了，网络可能不太顺。";
            }
            catch (Exception ex)
            {
                return "下载失败：" + ex.Message;
            }
            finally
            {
                try { if (File.Exists(tmpPath)) File.Delete(tmpPath); } catch (Exception) { }
            }
        }

        /// <summary>看头两个字节是不是 MZ，避免把网页错误页当成 exe 存下来。</summary>
        public static bool LooksLikeExe(string path)
        {
            try
            {
                using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    int first = stream.ReadByte();
                    int second = stream.ReadByte();
                    return first == 'M' && second == 'Z';
                }
            }
            catch (Exception)
            {
                return false;
            }
        }
    }
}

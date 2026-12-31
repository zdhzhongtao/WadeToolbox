using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace MdViewer.Core
{
    public sealed class IndexedTask
    {
        /// <summary>1-based 源码行号。</summary>
        public int Line { get; set; }

        /// <summary>0-based 文档内任务序号（与 TaskListToggler 一致）。</summary>
        public int TaskIndex { get; set; }

        public bool Done { get; set; }
        public string Text { get; set; } = string.Empty;
    }

    public sealed class IndexedWikiRef
    {
        public string Target { get; set; } = string.Empty;
        public string TargetFileName { get; set; } = string.Empty;
        public string TargetStem { get; set; } = string.Empty;
        public string Snippet { get; set; } = string.Empty;
    }

    public sealed class IndexedDocument
    {
        public string Path { get; set; } = string.Empty;
        public string RootPath { get; set; } = string.Empty;
        public string RelativePath { get; set; } = string.Empty;
        public string FileName { get; set; } = string.Empty;
        public long LastWriteUtcTicks { get; set; }
        public long FileLength { get; set; }
        public string Title { get; set; } = string.Empty;
        public List<string> Headings { get; set; } = new List<string>();
        public List<string> Tags { get; set; } = new List<string>();
        public List<IndexedTask> Tasks { get; set; } = new List<IndexedTask>();
        public List<IndexedWikiRef> WikiRefs { get; set; } = new List<IndexedWikiRef>();

        /// <summary>内存态轻量正文缓存（不落盘，单文件上限 512KB）。</summary>
        [JsonIgnore]
        public string SearchableText { get; set; }
    }

    public sealed class WorkspaceIndexSnapshot
    {
        public int Version { get; set; } = 1;
        public List<IndexedDocument> Documents { get; set; } = new List<IndexedDocument>();
    }

    public sealed class WorkspaceSearchOptions
    {
        public string Tag { get; set; }
        public string RootPath { get; set; }
        public int Limit { get; set; } = 200;
        public bool UseRegex { get; set; }
        public bool CaseSensitive { get; set; }
        public bool Fuzzy { get; set; }
    }

    public sealed class OutgoingLink
    {
        public string Target { get; set; } = string.Empty;
        public string ResolvedPath { get; set; }
        public bool Exists { get; set; }
        public string Snippet { get; set; } = string.Empty;
    }

    public sealed class WorkspaceSearchHit
    {
        public string Path { get; set; } = string.Empty;
        public string RootPath { get; set; } = string.Empty;
        public string RelativePath { get; set; } = string.Empty;
        public string FileName { get; set; } = string.Empty;
        public string Title { get; set; } = string.Empty;
        public string Snippet { get; set; } = string.Empty;
        public int Score { get; set; }
        public List<string> Tags { get; set; } = new List<string>();
    }

    public sealed class WorkspaceTagSummary
    {
        public string Tag { get; set; } = string.Empty;
        public int Count { get; set; }
    }

    public sealed class WorkspaceTaskFilter
    {
        /// <summary>open / done / all（默认 open）。</summary>
        public string Status { get; set; } = "open";
        public string RootPath { get; set; }
        public string Query { get; set; }
        public int Limit { get; set; } = 500;
    }

    public sealed class WorkspaceTaskHit
    {
        public string Path { get; set; } = string.Empty;
        public string RootPath { get; set; } = string.Empty;
        public string RelativePath { get; set; } = string.Empty;
        public string FileName { get; set; } = string.Empty;
        public string Title { get; set; } = string.Empty;
        public int Line { get; set; }
        public int TaskIndex { get; set; }
        public bool Done { get; set; }
        public string Text { get; set; } = string.Empty;
    }

    /// <summary>
    /// 统一书库增量索引引擎（纯 net10.0，零第三方依赖）：
    /// 按 (LastWriteUtcTicks, FileLength) 增量跳过未改文件，并发受控扫描，
    /// 统一支撑书库全文检索、Ctrl+K 快切、反链查询、标签聚合与跨书库待办视图。
    /// </summary>
    public sealed class WorkspaceIndex : IDisposable
    {
        public const long MaxIndexedFileBytes = 2L * 1024 * 1024;
        public const int MaxSearchableTextChars = 512 * 1024;

        private static readonly HashSet<string> MarkdownExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".md", ".markdown", ".mdown", ".txt"
        };

        private static readonly HashSet<string> BrowsableExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".md", ".markdown", ".mdown", ".txt", ".epub"
        };

        private static readonly HashSet<string> SkipDirectories = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            ".git", ".svn", ".hg", "node_modules", "bin", "obj", ".vs", ".idea", "packages"
        };

        private static readonly Regex FenceLineRegex = new Regex(@"^\s{0,3}(?:>\s*)*(`{3,}|~{3,})(.*)$", RegexOptions.Compiled);
        private static readonly Regex HeadingLineRegex = new Regex(@"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", RegexOptions.Compiled);
        private static readonly Regex TaskLineRegex = new Regex(@"^\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[([ xX])\](?:\s+(.*))?$", RegexOptions.Compiled);
        private static readonly Regex WikiLinkRegex = new Regex(@"\[\[([^\[\]\r\n]+)\]\]", RegexOptions.Compiled);
        private static readonly Regex InlineCodeRegex = new Regex(@"`[^`]*`", RegexOptions.Compiled);
        private static readonly Regex UrlRegex = new Regex(@"https?://[^\s<>()]+", RegexOptions.IgnoreCase | RegexOptions.Compiled);
        private static readonly Regex MarkdownLinkTargetRegex = new Regex(@"\]\([^)]*\)", RegexOptions.Compiled);
        private static readonly Regex InlineTagRegex = new Regex(
            @"(?:^|[\s,，。；;（(\[【])#([\p{L}\p{Lo}_][\p{L}\p{Lo}\p{Nd}_\-/]{0,48})",
            RegexOptions.Compiled);
        private static readonly Regex HexColorRegex = new Regex(@"^[0-9a-fA-F]{3}([0-9a-fA-F]{3})?([0-9a-fA-F]{2})?$", RegexOptions.Compiled);

        private static readonly JsonSerializerOptions CacheJsonOptions = new JsonSerializerOptions
        {
            WriteIndented = false,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.Never
        };

        private static readonly MdViewerJsonContext CacheJsonCtx =
            new MdViewerJsonContext(new JsonSerializerOptions(CacheJsonOptions));

        private readonly ReaderWriterLockSlim _lock = new ReaderWriterLockSlim(LockRecursionPolicy.NoRecursion);
        private readonly object _cacheLoadLock = new object();
        private readonly SemaphoreSlim _refreshGate = new SemaphoreSlim(1, 1);
        private readonly Dictionary<string, IndexedDocument> _docs =
            new Dictionary<string, IndexedDocument>(StringComparer.OrdinalIgnoreCase);
        private readonly List<string> _roots = new List<string>();
        private readonly string _cachePath;
        private bool _cacheLoaded;
        private bool _disposed;

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try { _refreshGate.Dispose(); } catch (Exception) { }
            try { _lock.Dispose(); } catch (Exception) { }
        }

        public WorkspaceIndex(string cachePath = null)
        {
            _cachePath = string.IsNullOrWhiteSpace(cachePath) ? null : Path.GetFullPath(cachePath);
        }

        public static string DefaultCachePath()
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            return Path.Combine(local, "MdViewer", "index", "workspace-index-v1.json");
        }

        public int DocumentCount
        {
            get
            {
                _lock.EnterReadLock();
                try { return _docs.Count; }
                finally { _lock.ExitReadLock(); }
            }
        }

        public bool ContainsRootFor(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return false;
            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception) { return false; }

            _lock.EnterReadLock();
            try
            {
                return FindBestRootLocked(full) != null;
            }
            finally { _lock.ExitReadLock(); }
        }

        public void LoadCacheIfNeeded()
        {
            if (string.IsNullOrWhiteSpace(_cachePath)) return;
            lock (_cacheLoadLock)
            {
                if (_cacheLoaded) return;
                _cacheLoaded = true;
                try
                {
                    var snapshot = AtomicFile.ReadJsonTyped(_cachePath, CacheJsonCtx.WorkspaceIndexSnapshot);
                    if (snapshot == null || snapshot.Version != 1 || snapshot.Documents == null) return;

                    _lock.EnterWriteLock();
                    try
                    {
                        foreach (var doc in snapshot.Documents)
                        {
                            if (doc == null || string.IsNullOrWhiteSpace(doc.Path)) continue;
                            if (doc.Headings == null) doc.Headings = new List<string>();
                            if (doc.Tags == null) doc.Tags = new List<string>();
                            if (doc.Tasks == null) doc.Tasks = new List<IndexedTask>();
                            if (doc.WikiRefs == null) doc.WikiRefs = new List<IndexedWikiRef>();
                            if (!_docs.ContainsKey(doc.Path))
                                _docs[doc.Path] = doc;
                        }
                    }
                    finally { _lock.ExitWriteLock(); }
                }
                catch (Exception)
                {
                    // 缓存损坏时静默忽略，后续增量扫描自动重建
                }
            }
        }

        public void SaveCache()
        {
            if (string.IsNullOrWhiteSpace(_cachePath)) return;
            WorkspaceIndexSnapshot snapshot;
            _lock.EnterReadLock();
            try
            {
                snapshot = new WorkspaceIndexSnapshot
                {
                    Version = 1,
                    Documents = new List<IndexedDocument>(_docs.Values)
                };
            }
            finally { _lock.ExitReadLock(); }

            try
            {
                AtomicFile.WriteJsonTyped(_cachePath, snapshot, CacheJsonCtx.WorkspaceIndexSnapshot);
            }
            catch (Exception)
            {
                // 写缓存失败不影响内存态使用
            }
        }

        /// <summary>
        /// 增量构建或刷新全部书库根目录。未改动文件（mtime + length 一致）直接复用缓存，零磁盘读取。
        /// 返回本次重新解析的文件数量。
        /// </summary>
        public Task<int> BuildOrRefreshAsync(IReadOnlyList<string> roots, CancellationToken ct = default)
        {
            return Task.Run(() => BuildOrRefresh(roots, ct), ct);
        }

        public int BuildOrRefresh(IReadOnlyList<string> roots, CancellationToken ct = default)
        {
            if (_disposed) return 0;
            _refreshGate.Wait(ct);
            try
            {
                return BuildOrRefreshCore(roots, ct);
            }
            finally
            {
                if (!_disposed) _refreshGate.Release();
            }
        }

        private int BuildOrRefreshCore(IReadOnlyList<string> roots, CancellationToken ct)
        {
            LoadCacheIfNeeded();

            var normalizedRoots = NormalizeRoots(roots);

            // 1. 枚举所有书库下的候选文件（仅做 stat，不读内容）
            var discovered = new Dictionary<string, FileCandidate>(StringComparer.OrdinalIgnoreCase);
            foreach (string root in normalizedRoots)
            {
                ct.ThrowIfCancellationRequested();
                if (!Directory.Exists(root)) continue;
                EnumerateCandidates(root, discovered, ct);
            }

            // 2. 与已有缓存比对 (LastWriteUtcTicks, FileLength)
            var toScan = new List<FileCandidate>();
            var reused = new List<IndexedDocument>(discovered.Count);

            _lock.EnterReadLock();
            try
            {
                foreach (var kv in discovered)
                {
                    FileCandidate c = kv.Value;
                    if (_docs.TryGetValue(c.Path, out IndexedDocument existing)
                        && existing.LastWriteUtcTicks == c.LastWriteUtcTicks
                        && existing.FileLength == c.FileLength
                        && string.Equals(existing.RootPath, c.RootPath, StringComparison.OrdinalIgnoreCase))
                    {
                        reused.Add(existing);
                    }
                    else
                    {
                        toScan.Add(c);
                    }
                }
            }
            finally { _lock.ExitReadLock(); }

            // 3. 受控并发解析新增或已修改的文件
            var scanned = new ConcurrentBag<IndexedDocument>();
            if (toScan.Count > 0)
            {
                var parallelOptions = new ParallelOptions
                {
                    MaxDegreeOfParallelism = Math.Max(1, Math.Min(4, Environment.ProcessorCount)),
                    CancellationToken = ct
                };
                Parallel.ForEach(toScan, parallelOptions, candidate =>
                {
                    ct.ThrowIfCancellationRequested();
                    IndexedDocument parsed = ScanDocument(candidate.Path, candidate.RootPath, candidate.LastWriteUtcTicks, candidate.FileLength);
                    if (parsed != null) scanned.Add(parsed);
                });
            }

            // 4. 原子替换内存索引（剔除已删除或已移除书库的文档）
            bool changed = toScan.Count > 0;
            _lock.EnterWriteLock();
            try
            {
                int prevCount = _docs.Count;
                _roots.Clear();
                _roots.AddRange(normalizedRoots);

                _docs.Clear();
                foreach (var doc in reused) _docs[doc.Path] = doc;
                foreach (var doc in scanned) _docs[doc.Path] = doc;

                if (_docs.Count != prevCount) changed = true;
            }
            finally { _lock.ExitWriteLock(); }

            if (changed) SaveCache();
            return toScan.Count;
        }

        /// <summary>单文件增量更新（毫秒级）。若文件不存在或超限则移除。</summary>
        public bool UpsertFile(string path, string root = null)
        {
            if (string.IsNullOrWhiteSpace(path)) return false;
            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception) { return false; }

            string ext = Path.GetExtension(full) ?? string.Empty;
            if (!BrowsableExtensions.Contains(ext)) return false;

            FileInfo info;
            try
            {
                info = new FileInfo(full);
                if (!info.Exists)
                {
                    RemoveFile(full);
                    return false;
                }
            }
            catch (Exception) { return false; }

            string resolvedRoot = NormalizeRootPath(root);
            if (resolvedRoot == null)
            {
                _lock.EnterReadLock();
                try { resolvedRoot = FindBestRootLocked(full); }
                finally { _lock.ExitReadLock(); }
            }
            if (resolvedRoot == null) resolvedRoot = Path.GetDirectoryName(full) ?? string.Empty;

            IndexedDocument doc = ScanDocument(full, resolvedRoot, info.LastWriteTimeUtc.Ticks, info.Length);
            if (doc == null) return false;

            _lock.EnterWriteLock();
            try
            {
                _docs[full] = doc;
            }
            finally { _lock.ExitWriteLock(); }
            return true;
        }

        /// <summary>单文件或整棵子目录前缀移除。</summary>
        public int RemoveFile(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return 0;
            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception) { full = path; }

            string dirPrefix = full.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
            _lock.EnterWriteLock();
            try
            {
                int removed = 0;
                if (_docs.Remove(full)) removed++;

                var toDelete = new List<string>();
                foreach (string key in _docs.Keys)
                {
                    if (key.StartsWith(dirPrefix, StringComparison.OrdinalIgnoreCase))
                        toDelete.Add(key);
                }
                foreach (string key in toDelete)
                {
                    if (_docs.Remove(key)) removed++;
                }
                return removed;
            }
            finally { _lock.ExitWriteLock(); }
        }

        /// <summary>列出书库中匹配文件名/路径的文件（供 Ctrl+K 快切，解除 500 文件上限）。</summary>
        public List<IndexedDocument> ListFiles(string query = null, int limit = 2000)
        {
            if (limit < 1) limit = 1;
            string q = (query ?? string.Empty).Trim();

            List<IndexedDocument> snapshot;
            _lock.EnterReadLock();
            try { snapshot = new List<IndexedDocument>(_docs.Values); }
            finally { _lock.ExitReadLock(); }

            if (q.Length == 0)
            {
                snapshot.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
                if (snapshot.Count > limit) snapshot.RemoveRange(limit, snapshot.Count - limit);
                return snapshot;
            }

            var scored = new List<KeyValuePair<int, IndexedDocument>>();
            foreach (var doc in snapshot)
            {
                int score = ScoreFileQuery(doc, q);
                if (score >= 0) scored.Add(new KeyValuePair<int, IndexedDocument>(score, doc));
            }
            scored.Sort((a, b) =>
            {
                int cmp = b.Key.CompareTo(a.Key);
                return cmp != 0 ? cmp : string.Compare(a.Value.RelativePath, b.Value.RelativePath, StringComparison.OrdinalIgnoreCase);
            });

            var result = new List<IndexedDocument>(Math.Min(limit, scored.Count));
            for (int i = 0; i < scored.Count && i < limit; i++)
                result.Add(scored[i].Value);
            return result;
        }

        /// <summary>
        /// 全文与元数据多关键词检索（空格分隔 AND 匹配），按相关性排序：
        /// 文件名 > 文档标题 > 子标题 > 标签 > 正文。
        /// </summary>
        public List<WorkspaceSearchHit> Search(string query, WorkspaceSearchOptions options = null)
        {
            options = options ?? new WorkspaceSearchOptions();
            int limit = options.Limit > 0 ? options.Limit : 200;
            string tagFilter = string.IsNullOrWhiteSpace(options.Tag) ? null : options.Tag.Trim().TrimStart('#');
            string rootFilter = NormalizeRootPath(options.RootPath);

            var searchOpts = new SearchOptions
            {
                UseRegex = options.UseRegex,
                CaseSensitive = options.CaseSensitive,
                Fuzzy = options.Fuzzy
            };

            string rawQuery = (query ?? string.Empty).Trim();
            Regex compiledRegex = null;
            if (options.UseRegex && rawQuery.Length > 0)
            {
                if (!SearchMatcher.TryValidateRegex(rawQuery, options.CaseSensitive, out compiledRegex, out _))
                    return new List<WorkspaceSearchHit>();
            }

            string[] terms = options.UseRegex
                ? (rawQuery.Length > 0 ? new[] { rawQuery } : Array.Empty<string>())
                : rawQuery.Split(new[] { ' ', '\t', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);

            StringComparison strCmp = options.CaseSensitive ? StringComparison.Ordinal : StringComparison.OrdinalIgnoreCase;

            List<IndexedDocument> snapshot;
            _lock.EnterReadLock();
            try { snapshot = new List<IndexedDocument>(_docs.Values); }
            finally { _lock.ExitReadLock(); }

            var hits = new List<WorkspaceSearchHit>();
            foreach (var doc in snapshot)
            {
                if (rootFilter != null && !string.Equals(doc.RootPath, rootFilter, StringComparison.OrdinalIgnoreCase))
                    continue;
                if (tagFilter != null && !HasTag(doc, tagFilter))
                    continue;

                if (terms.Length == 0)
                {
                    hits.Add(new WorkspaceSearchHit
                    {
                        Path = doc.Path,
                        RootPath = doc.RootPath,
                        RelativePath = doc.RelativePath,
                        FileName = doc.FileName,
                        Title = doc.Title,
                        Snippet = doc.Headings.Count > 0 ? doc.Headings[0] : doc.RelativePath,
                        Score = 10,
                        Tags = new List<string>(doc.Tags)
                    });
                    continue;
                }

                int totalScore = 0;
                bool matchedAll = true;
                string bestSnippet = null;
                string bodyText = null;

                for (int t = 0; t < terms.Length; t++)
                {
                    string term = terms[t];
                    int termScore = 0;

                    string stem = Path.GetFileNameWithoutExtension(doc.FileName);
                    if (options.UseRegex)
                    {
                        if (compiledRegex != null)
                        {
                            try
                            {
                                if (compiledRegex.IsMatch(doc.FileName))
                                    termScore = Math.Max(termScore, 350);
                                if (!string.IsNullOrEmpty(doc.Title) && compiledRegex.IsMatch(doc.Title))
                                    termScore = Math.Max(termScore, 260);
                                if (doc.Headings != null)
                                {
                                    for (int h = 0; h < doc.Headings.Count; h++)
                                    {
                                        if (compiledRegex.IsMatch(doc.Headings[h]))
                                        {
                                            termScore = Math.Max(termScore, 160);
                                            if (bestSnippet == null) bestSnippet = doc.Headings[h];
                                            break;
                                        }
                                    }
                                }
                                if (doc.Tags != null)
                                {
                                    for (int g = 0; g < doc.Tags.Count; g++)
                                    {
                                        if (compiledRegex.IsMatch(doc.Tags[g]))
                                        {
                                            termScore = Math.Max(termScore, 120);
                                            break;
                                        }
                                    }
                                }
                            }
                            catch (RegexMatchTimeoutException)
                            {
                                matchedAll = false;
                                break;
                            }
                        }
                    }
                    else
                    {
                        if (string.Equals(doc.FileName, term, strCmp)
                            || string.Equals(stem, term, strCmp))
                            termScore = Math.Max(termScore, 1000);
                        else if (doc.FileName.StartsWith(term, strCmp))
                            termScore = Math.Max(termScore, 500);
                        else if (doc.FileName.IndexOf(term, strCmp) >= 0)
                            termScore = Math.Max(termScore, 300);
                        else if (options.Fuzzy && SearchMatcher.MatchText(doc.FileName, term, searchOpts, out _, out _))
                            termScore = Math.Max(termScore, 140);

                        if (!string.IsNullOrEmpty(doc.Title))
                        {
                            if (string.Equals(doc.Title, term, strCmp))
                                termScore = Math.Max(termScore, 450);
                            else if (doc.Title.StartsWith(term, strCmp))
                                termScore = Math.Max(termScore, 320);
                            else if (doc.Title.IndexOf(term, strCmp) >= 0)
                                termScore = Math.Max(termScore, 220);
                            else if (options.Fuzzy && SearchMatcher.MatchText(doc.Title, term, searchOpts, out _, out _))
                                termScore = Math.Max(termScore, 90);
                        }

                        if (doc.Headings != null)
                        {
                            for (int h = 0; h < doc.Headings.Count; h++)
                            {
                                if (doc.Headings[h].IndexOf(term, strCmp) >= 0)
                                {
                                    termScore = Math.Max(termScore, 150);
                                    if (bestSnippet == null) bestSnippet = doc.Headings[h];
                                    break;
                                }
                            }
                        }

                        if (doc.Tags != null)
                        {
                            string stripped = term.TrimStart('#');
                            for (int g = 0; g < doc.Tags.Count; g++)
                            {
                                if (doc.Tags[g].IndexOf(stripped, strCmp) >= 0)
                                {
                                    termScore = Math.Max(termScore, 120);
                                    break;
                                }
                            }
                        }
                    }

                    if (MarkdownExtensions.Contains(Path.GetExtension(doc.Path) ?? string.Empty))
                    {
                        if (bodyText == null) bodyText = EnsureSearchableText(doc);
                        if (!string.IsNullOrEmpty(bodyText))
                        {
                            if (options.UseRegex && compiledRegex != null)
                            {
                                try
                                {
                                    Match bm = compiledRegex.Match(bodyText);
                                    if (bm.Success)
                                    {
                                        termScore = Math.Max(termScore, 60);
                                        if (bestSnippet == null)
                                            bestSnippet = BuildSnippet(bodyText, bm.Index, Math.Max(1, bm.Length));
                                    }
                                }
                                catch (RegexMatchTimeoutException)
                                {
                                    matchedAll = false;
                                    break;
                                }
                            }
                            else
                            {
                                int idx = bodyText.IndexOf(term, strCmp);
                                if (idx >= 0)
                                {
                                    termScore = Math.Max(termScore, 60);
                                    if (bestSnippet == null)
                                        bestSnippet = BuildSnippet(bodyText, idx, term.Length);
                                }
                                else if (options.Fuzzy && termScore == 0 && SearchMatcher.MatchText(bodyText, term, searchOpts, out int fIdx, out int fLen))
                                {
                                    termScore = Math.Max(termScore, 30);
                                    if (bestSnippet == null)
                                        bestSnippet = BuildSnippet(bodyText, fIdx, Math.Min(fLen, 64));
                                }
                            }
                        }
                    }

                    if (termScore == 0)
                    {
                        matchedAll = false;
                        break;
                    }
                    totalScore += termScore;
                }

                if (!matchedAll) continue;

                hits.Add(new WorkspaceSearchHit
                {
                    Path = doc.Path,
                    RootPath = doc.RootPath,
                    RelativePath = doc.RelativePath,
                    FileName = doc.FileName,
                    Title = doc.Title,
                    Snippet = string.IsNullOrEmpty(bestSnippet) ? doc.RelativePath : bestSnippet,
                    Score = totalScore,
                    Tags = new List<string>(doc.Tags)
                });
            }

            hits.Sort((a, b) =>
            {
                int cmp = b.Score.CompareTo(a.Score);
                return cmp != 0 ? cmp : string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase);
            });

            if (hits.Count > limit) hits.RemoveRange(limit, hits.Count - limit);
            return hits;
        }

        /// <summary>按绝对路径获取已索引文档元数据。</summary>
        public IndexedDocument GetDocument(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return null;
            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception) { return null; }

            _lock.EnterReadLock();
            try
            {
                return _docs.TryGetValue(full, out IndexedDocument doc) ? doc : null;
            }
            finally { _lock.ExitReadLock(); }
        }

        /// <summary>解析指定文档的所有正向 [[wikilink]] 双链及其解析结果。</summary>
        public List<OutgoingLink> GetOutgoingLinks(string path)
        {
            var result = new List<OutgoingLink>();
            if (string.IsNullOrWhiteSpace(path)) return result;
            string full;
            try { full = Path.GetFullPath(path); }
            catch (Exception) { return result; }

            IndexedDocument doc = GetDocument(full);
            if (doc == null && File.Exists(full))
            {
                string dir = Path.GetDirectoryName(full) ?? string.Empty;
                var info = new FileInfo(full);
                doc = ScanDocument(full, dir, info.LastWriteTimeUtc.Ticks, info.Length);
            }
            if (doc == null || doc.WikiRefs == null || doc.WikiRefs.Count == 0) return result;

            List<string> rootsSnapshot;
            _lock.EnterReadLock();
            try { rootsSnapshot = new List<string>(_roots); }
            finally { _lock.ExitReadLock(); }

            string docDir = Path.GetDirectoryName(full) ?? doc.RootPath;
            foreach (var r in doc.WikiRefs)
            {
                string resolved = WikiLinks.ResolveTarget(docDir, r.Target);
                if (resolved == null && !string.IsNullOrEmpty(doc.RootPath))
                    resolved = WikiLinks.ResolveTarget(doc.RootPath, r.Target);
                if (resolved == null)
                {
                    foreach (string root in rootsSnapshot)
                    {
                        resolved = WikiLinks.ResolveTarget(root, r.Target);
                        if (resolved != null) break;
                    }
                }

                result.Add(new OutgoingLink
                {
                    Target = r.Target,
                    ResolvedPath = resolved,
                    Exists = resolved != null && File.Exists(resolved),
                    Snippet = r.Snippet
                });
            }
            return result;
        }

        /// <summary>基于内存索引秒级返回引用目标文档的全部反向链接。</summary>
        public List<Backlink> GetBacklinks(string targetPath, int maxResults = 50)
        {
            var result = new List<Backlink>();
            if (string.IsNullOrWhiteSpace(targetPath)) return result;

            string targetFull;
            try { targetFull = Path.GetFullPath(targetPath); }
            catch (Exception) { return result; }

            string targetFileName = Path.GetFileName(targetFull);
            string targetStem = Path.GetFileNameWithoutExtension(targetFull);

            List<IndexedDocument> snapshot;
            _lock.EnterReadLock();
            try { snapshot = new List<IndexedDocument>(_docs.Values); }
            finally { _lock.ExitReadLock(); }

            foreach (var doc in snapshot)
            {
                if (NoteStore.SamePath(doc.Path, targetFull)) continue;
                if (doc.WikiRefs == null || doc.WikiRefs.Count == 0) continue;

                string fileDir = Path.GetDirectoryName(doc.Path) ?? doc.RootPath;
                for (int i = 0; i < doc.WikiRefs.Count; i++)
                {
                    var item = doc.WikiRefs[i];
                    bool nameMayMatch =
                        string.Equals(item.TargetStem, targetStem, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(item.TargetFileName, targetFileName, StringComparison.OrdinalIgnoreCase)
                        || string.Equals(item.TargetFileName, targetStem, StringComparison.OrdinalIgnoreCase);
                    if (!nameMayMatch) continue;

                    string resolved = WikiLinks.ResolveTarget(fileDir, item.Target);
                    if (resolved == null && !string.IsNullOrEmpty(doc.RootPath))
                        resolved = WikiLinks.ResolveTarget(doc.RootPath, item.Target);

                    bool referencesTarget = resolved != null
                        ? NoteStore.SamePath(resolved, targetFull)
                        : string.Equals(item.TargetStem, targetStem, StringComparison.OrdinalIgnoreCase);

                    if (referencesTarget)
                    {
                        result.Add(new Backlink
                        {
                            Path = doc.Path,
                            Title = string.IsNullOrEmpty(doc.Title) ? Path.GetFileNameWithoutExtension(doc.Path) : doc.Title,
                            RelativePath = doc.RelativePath,
                            Snippet = item.Snippet
                        });
                        break;
                    }
                }
            }

            result.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
            if (maxResults > 0 && result.Count > maxResults)
                result.RemoveRange(maxResults, result.Count - maxResults);
            return result;
        }

        /// <summary>聚合书库全部标签及对应文档数（按计数降序、标签名升序）。</summary>
        public List<WorkspaceTagSummary> GetAllTags()
        {
            var counts = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
            var display = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

            _lock.EnterReadLock();
            try
            {
                foreach (var doc in _docs.Values)
                {
                    if (doc.Tags == null) continue;
                    foreach (string tag in doc.Tags)
                    {
                        if (string.IsNullOrWhiteSpace(tag)) continue;
                        if (!display.ContainsKey(tag)) display[tag] = tag;
                        counts[tag] = counts.TryGetValue(tag, out int c) ? c + 1 : 1;
                    }
                }
            }
            finally { _lock.ExitReadLock(); }

            var list = new List<WorkspaceTagSummary>(counts.Count);
            foreach (var kv in counts)
                list.Add(new WorkspaceTagSummary { Tag = display[kv.Key], Count = kv.Value });

            list.Sort((a, b) =>
            {
                int cmp = b.Count.CompareTo(a.Count);
                return cmp != 0 ? cmp : string.Compare(a.Tag, b.Tag, StringComparison.OrdinalIgnoreCase);
            });
            return list;
        }

        /// <summary>按标签筛选文档列表。</summary>
        public List<IndexedDocument> GetDocumentsByTag(string tag)
        {
            var result = new List<IndexedDocument>();
            if (string.IsNullOrWhiteSpace(tag)) return result;
            string clean = tag.Trim().TrimStart('#');

            _lock.EnterReadLock();
            try
            {
                foreach (var doc in _docs.Values)
                {
                    if (HasTag(doc, clean)) result.Add(doc);
                }
            }
            finally { _lock.ExitReadLock(); }

            result.Sort((a, b) => string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase));
            return result;
        }

        /// <summary>聚合书库跨文档待办任务。</summary>
        public List<WorkspaceTaskHit> GetAllTasks(WorkspaceTaskFilter filter = null)
        {
            filter = filter ?? new WorkspaceTaskFilter();
            string status = (filter.Status ?? "open").Trim().ToLowerInvariant();
            string rootFilter = NormalizeRootPath(filter.RootPath);
            string query = (filter.Query ?? string.Empty).Trim();
            int limit = filter.Limit > 0 ? filter.Limit : 500;

            var result = new List<WorkspaceTaskHit>();
            _lock.EnterReadLock();
            try
            {
                foreach (var doc in _docs.Values)
                {
                    if (rootFilter != null && !string.Equals(doc.RootPath, rootFilter, StringComparison.OrdinalIgnoreCase))
                        continue;
                    if (doc.Tasks == null || doc.Tasks.Count == 0) continue;

                    foreach (var task in doc.Tasks)
                    {
                        if (status == "open" && task.Done) continue;
                        if (status == "done" && !task.Done) continue;
                        if (query.Length > 0
                            && task.Text.IndexOf(query, StringComparison.OrdinalIgnoreCase) < 0
                            && doc.FileName.IndexOf(query, StringComparison.OrdinalIgnoreCase) < 0
                            && doc.Title.IndexOf(query, StringComparison.OrdinalIgnoreCase) < 0)
                            continue;

                        result.Add(new WorkspaceTaskHit
                        {
                            Path = doc.Path,
                            RootPath = doc.RootPath,
                            RelativePath = doc.RelativePath,
                            FileName = doc.FileName,
                            Title = doc.Title,
                            Line = task.Line,
                            TaskIndex = task.TaskIndex,
                            Done = task.Done,
                            Text = task.Text
                        });
                    }
                }
            }
            finally { _lock.ExitReadLock(); }

            result.Sort((a, b) =>
            {
                int cmp = a.Done.CompareTo(b.Done);
                if (cmp != 0) return cmp;
                cmp = string.Compare(a.RelativePath, b.RelativePath, StringComparison.OrdinalIgnoreCase);
                return cmp != 0 ? cmp : a.Line.CompareTo(b.Line);
            });

            if (result.Count > limit) result.RemoveRange(limit, result.Count - limit);
            return result;
        }

        // ───────────────────────── 内部实现 ─────────────────────────

        private sealed class FileCandidate
        {
            public string Path;
            public string RootPath;
            public long LastWriteUtcTicks;
            public long FileLength;
        }

        private string FindBestRootLocked(string fullPath)
        {
            string best = null;
            foreach (string root in _roots)
            {
                string prefix = root.TrimEnd('\\', '/') + Path.DirectorySeparatorChar;
                if (fullPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)
                    && (best == null || root.Length > best.Length))
                {
                    best = root;
                }
            }
            return best;
        }

        private static List<string> NormalizeRoots(IReadOnlyList<string> roots)
        {
            var list = new List<string>();
            if (roots == null) return list;
            var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string raw in roots)
            {
                string norm = NormalizeRootPath(raw);
                if (norm != null && seen.Add(norm)) list.Add(norm);
            }
            return list;
        }

        private static string NormalizeRootPath(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return null;
            string value = raw.Trim().Trim('"');
            if (value.Length == 0) return null;
            try { value = Path.GetFullPath(value); }
            catch (Exception) { return null; }
            if (value.Length > 3) value = value.TrimEnd('\\', '/');
            return value.Length == 0 ? null : value;
        }

        private static void EnumerateCandidates(string root, Dictionary<string, FileCandidate> output, CancellationToken ct)
        {
            var stack = new Stack<DirectoryInfo>();
            stack.Push(new DirectoryInfo(root));

            while (stack.Count > 0)
            {
                ct.ThrowIfCancellationRequested();
                DirectoryInfo dir = stack.Pop();

                try
                {
                    foreach (DirectoryInfo sub in dir.EnumerateDirectories())
                    {
                        string name = sub.Name;
                        if (string.IsNullOrEmpty(name)) continue;
                        if (name[0] == '.') continue;
                        if (SkipDirectories.Contains(name)) continue;
                        if ((sub.Attributes & (FileAttributes.Hidden | FileAttributes.ReparsePoint)) != 0)
                            continue;
                        stack.Push(sub);
                    }
                }
                catch (Exception) { }

                try
                {
                    foreach (FileInfo info in dir.EnumerateFiles())
                    {
                        string ext = info.Extension;
                        if (string.IsNullOrEmpty(ext) || !BrowsableExtensions.Contains(ext)) continue;
                        long len = info.Length;
                        if (MarkdownExtensions.Contains(ext) && len > MaxIndexedFileBytes)
                            continue;

                        string full = info.FullName;
                        if (!output.ContainsKey(full))
                        {
                            output[full] = new FileCandidate
                            {
                                Path = full,
                                RootPath = root,
                                LastWriteUtcTicks = info.LastWriteTimeUtc.Ticks,
                                FileLength = len
                            };
                        }
                    }
                }
                catch (Exception) { }
            }
        }

        private static IndexedDocument ScanDocument(string fullPath, string rootPath, long lastWriteTicks, long fileLength)
        {
            string fileName = Path.GetFileName(fullPath);
            string relPath;
            try
            {
                relPath = !string.IsNullOrEmpty(rootPath)
                    ? Path.GetRelativePath(rootPath, fullPath).Replace('\\', '/')
                    : fileName;
            }
            catch (Exception)
            {
                relPath = fileName;
            }

            var doc = new IndexedDocument
            {
                Path = fullPath,
                RootPath = rootPath ?? string.Empty,
                RelativePath = relPath,
                FileName = fileName,
                LastWriteUtcTicks = lastWriteTicks,
                FileLength = fileLength,
                Title = Path.GetFileNameWithoutExtension(fileName)
            };

            string ext = Path.GetExtension(fullPath) ?? string.Empty;
            if (!MarkdownExtensions.Contains(ext) || fileLength <= 0 || fileLength > MaxIndexedFileBytes)
                return doc;

            string text;
            try
            {
                text = TextLoader.ReadAllText(fullPath);
            }
            catch (Exception)
            {
                return doc;
            }

            PopulateMetadataFromMarkdown(doc, text);
            return doc;
        }

        internal static void PopulateMetadataFromMarkdown(IndexedDocument doc, string rawText)
        {
            string text = rawText ?? string.Empty;
            string normalized = text.Replace("\r\n", "\n").Replace('\r', '\n');

            FrontMatter fm;
            string body = FrontMatter.Split(normalized, out fm);

            var tagSeen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (fm.Found)
            {
                if (!string.IsNullOrWhiteSpace(fm.Title))
                    doc.Title = fm.Title.Trim();
                foreach (string t in fm.Tags)
                {
                    string clean = (t ?? string.Empty).Trim().TrimStart('#');
                    if (clean.Length > 0 && tagSeen.Add(clean))
                        doc.Tags.Add(clean);
                }
            }

            // 计算正文起始行号（1-based），保证 task.Line 与原始源码精确对应
            int bodyStartLine = 1;
            if (fm.Found)
            {
                int bodyOffset = normalized.Length - body.Length;
                for (int i = 0; i < bodyOffset && i < normalized.Length; i++)
                    if (normalized[i] == '\n') bodyStartLine++;
            }

            string[] lines = body.Split('\n');
            char fenceChar = '\0';
            int fenceLen = 0;
            bool titleFromH1 = !fm.Found || string.IsNullOrWhiteSpace(fm.Title);
            int taskIndex = 0;

            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i];
                if (line.Length == 0) continue;

                // 仅在行中可能出现围栏字符时才跑围栏正则
                if (line.IndexOf('`') >= 0 || line.IndexOf('~') >= 0)
                {
                    var fence = FenceLineRegex.Match(line);
                    if (fence.Success)
                    {
                        string marker = fence.Groups[1].Value;
                        string info = fence.Groups[2].Value;
                        if (fenceChar == '\0')
                        {
                            if (marker[0] != '`' || info.IndexOf('`') < 0)
                            {
                                fenceChar = marker[0];
                                fenceLen = marker.Length;
                                continue;
                            }
                        }
                        else if (marker[0] == fenceChar && marker.Length >= fenceLen && string.IsNullOrWhiteSpace(info))
                        {
                            fenceChar = '\0';
                            fenceLen = 0;
                            continue;
                        }
                    }
                }

                if (fenceChar != '\0') continue;

                // 跳过缩进代码块（4 空格或 Tab 开头，且非列表任务行）
                bool mayBeTask = line.IndexOf('[') >= 0 && line.IndexOf(']') >= 0;
                bool indentedCode = line[0] == '\t'
                    || (line.StartsWith("    ", StringComparison.Ordinal) && (!mayBeTask || !TaskLineRegex.IsMatch(line)));
                if (indentedCode) continue;

                // 1. 标题（首非空字符为 '#' 时才跑正则）
                bool isHeading = false;
                if (line.IndexOf('#') >= 0)
                {
                    var headingMatch = HeadingLineRegex.Match(line);
                    if (headingMatch.Success)
                    {
                        isHeading = true;
                        int level = headingMatch.Groups[1].Value.Length;
                        string headingText = headingMatch.Groups[2].Value.Trim();
                        if (headingText.Length > 0)
                        {
                            if (doc.Headings.Count < 128) doc.Headings.Add(headingText);
                            if (titleFromH1 && level == 1)
                            {
                                doc.Title = headingText;
                                titleFromH1 = false;
                            }
                        }
                    }
                }

                // 2. 任务项（含 '[' 和 ']' 才跑正则）
                if (mayBeTask)
                {
                    var taskMatch = TaskLineRegex.Match(line);
                    if (taskMatch.Success)
                    {
                        bool done = taskMatch.Groups[1].Value != " ";
                        string taskText = taskMatch.Groups[2].Success ? taskMatch.Groups[2].Value.Trim() : string.Empty;
                        doc.Tasks.Add(new IndexedTask
                        {
                            Line = bodyStartLine + i,
                            TaskIndex = taskIndex++,
                            Done = done,
                            Text = taskText
                        });
                    }
                }

                // 3. Wiki 双链
                if (line.IndexOf("[[", StringComparison.Ordinal) >= 0)
                {
                    foreach (Match wm in WikiLinkRegex.Matches(line))
                    {
                        string inner = (wm.Groups[1].Value ?? string.Empty).Trim();
                        int pipe = inner.IndexOf('|');
                        if (pipe >= 0) inner = inner.Substring(0, pipe).Trim();
                        int hash = inner.IndexOf('#');
                        if (hash >= 0) inner = inner.Substring(0, hash).Trim();
                        if (inner.Length == 0) continue;

                        string normTarget = inner.Replace('/', '\\');
                        string snippet = line.Replace('\t', ' ').Trim();
                        if (snippet.Length > 160) snippet = snippet.Substring(0, 159) + "…";

                        doc.WikiRefs.Add(new IndexedWikiRef
                        {
                            Target = inner,
                            TargetFileName = Path.GetFileName(normTarget),
                            TargetStem = Path.GetFileNameWithoutExtension(normTarget),
                            Snippet = snippet
                        });
                    }
                }

                // 4. 正文 #tag（排除标题行、行内代码、URL、Markdown 链接目标、十六进制颜色）
                if (!isHeading && line.IndexOf('#') >= 0)
                {
                    string scrubbed = line;
                    if (scrubbed.IndexOf('`') >= 0) scrubbed = InlineCodeRegex.Replace(scrubbed, " ");
                    if (scrubbed.IndexOf("http", StringComparison.OrdinalIgnoreCase) >= 0) scrubbed = UrlRegex.Replace(scrubbed, " ");
                    if (scrubbed.IndexOf("](", StringComparison.Ordinal) >= 0) scrubbed = MarkdownLinkTargetRegex.Replace(scrubbed, "]()");

                    foreach (Match tm in InlineTagRegex.Matches(scrubbed))
                    {
                        string tag = tm.Groups[1].Value.TrimEnd('/', '-', '_');
                        if (tag.Length == 0) continue;
                        if (HexColorRegex.IsMatch(tag)) continue;
                        if (tagSeen.Add(tag)) doc.Tags.Add(tag);
                    }
                }
            }

            doc.SearchableText = body.Length > MaxSearchableTextChars
                ? body.Substring(0, MaxSearchableTextChars)
                : body;
        }

        private static string EnsureSearchableText(IndexedDocument doc)
        {
            if (doc.SearchableText != null) return doc.SearchableText;
            try
            {
                if (!File.Exists(doc.Path)) return string.Empty;
                var info = new FileInfo(doc.Path);
                if (info.Length <= 0 || info.Length > MaxIndexedFileBytes)
                {
                    doc.SearchableText = string.Empty;
                    return string.Empty;
                }
                string text = TextLoader.ReadAllText(doc.Path);
                FrontMatter fm;
                string body = FrontMatter.Split(text.Replace("\r\n", "\n").Replace('\r', '\n'), out fm);
                doc.SearchableText = body.Length > MaxSearchableTextChars
                    ? body.Substring(0, MaxSearchableTextChars)
                    : body;
                return doc.SearchableText;
            }
            catch (Exception)
            {
                doc.SearchableText = string.Empty;
                return string.Empty;
            }
        }

        private static bool HasTag(IndexedDocument doc, string tag)
        {
            if (doc.Tags == null || doc.Tags.Count == 0) return false;
            for (int i = 0; i < doc.Tags.Count; i++)
            {
                if (string.Equals(doc.Tags[i], tag, StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        private static int ScoreFileQuery(IndexedDocument doc, string query)
        {
            string fileName = doc.FileName ?? string.Empty;
            string stem = Path.GetFileNameWithoutExtension(fileName);
            string title = doc.Title ?? string.Empty;
            string rel = doc.RelativePath ?? string.Empty;

            if (string.Equals(fileName, query, StringComparison.OrdinalIgnoreCase)
                || string.Equals(stem, query, StringComparison.OrdinalIgnoreCase))
                return 1000;
            if (fileName.StartsWith(query, StringComparison.OrdinalIgnoreCase)) return 600;
            if (fileName.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0) return 400;
            if (title.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0) return 300;
            if (rel.IndexOf(query, StringComparison.OrdinalIgnoreCase) >= 0) return 200;

            // 子序列模糊匹配
            int ti = 0;
            string combined = fileName + " " + title + " " + rel;
            for (int qi = 0; qi < query.Length; qi++)
            {
                char qc = char.ToLowerInvariant(query[qi]);
                bool found = false;
                while (ti < combined.Length)
                {
                    if (char.ToLowerInvariant(combined[ti++]) == qc)
                    {
                        found = true;
                        break;
                    }
                }
                if (!found) return -1;
            }
            return 50;
        }

        private static string BuildSnippet(string text, int index, int matchLen)
        {
            int start = Math.Max(0, index - 36);
            int end = Math.Min(text.Length, index + matchLen + 64);
            string raw = text.Substring(start, end - start)
                .Replace('\r', ' ')
                .Replace('\n', ' ')
                .Replace('\t', ' ');

            var sb = new StringBuilder(raw.Length);
            bool prevSpace = false;
            for (int i = 0; i < raw.Length; i++)
            {
                char ch = raw[i];
                if (ch == ' ')
                {
                    if (!prevSpace) sb.Append(' ');
                    prevSpace = true;
                }
                else
                {
                    sb.Append(ch);
                    prevSpace = false;
                }
            }

            string compact = sb.ToString().Trim();
            if (start > 0) compact = "…" + compact;
            if (end < text.Length) compact += "…";
            return compact;
        }
    }
}

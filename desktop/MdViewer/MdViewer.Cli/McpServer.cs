using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using MdViewer.Core;

namespace MdViewer.Cli
{
    /// <summary>
    /// 零第三方依赖 Stdio MCP 服务器（JSON-RPC 2.0，同时兼容按行 NDJSON 与 Content-Length 帧头）。
    /// 提供 8 个只读/快照保护工具供 AI Agent 安全查询离线 Markdown 书库。
    /// </summary>
    public static class McpServer
    {
        private const string ProtocolVersion = "2024-11-05";

        private static readonly JsonSerializerOptions JsonOpts = new JsonSerializerOptions
        {
            WriteIndented = false,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
        };

        public static int Run(TextReader input, TextWriter output, IReadOnlyList<string> roots, string dataDir)
        {
            var effectiveRoots = (roots ?? Array.Empty<string>())
                .Where(r => !string.IsNullOrWhiteSpace(r) && Directory.Exists(r))
                .Select(r => Path.GetFullPath(r.Trim().Trim('"')))
                .Distinct(StringComparer.OrdinalIgnoreCase)
                .ToList();

            var index = new WorkspaceIndex();
            if (effectiveRoots.Count > 0)
            {
                try { index.BuildOrRefresh(effectiveRoots); }
                catch (Exception) { }
            }

            while (TryReadMessage(input, out string body, out bool useContentLength))
            {
                if (string.IsNullOrWhiteSpace(body)) continue;

                string response = HandleJsonRpc(body, index, effectiveRoots, dataDir);
                if (response != null)
                {
                    WriteMessage(output, response, useContentLength);
                    output.Flush();
                }
            }

            return CliRunner.ExitOk;
        }

        private static bool TryReadMessage(TextReader reader, out string body, out bool usedContentLength)
        {
            body = null;
            usedContentLength = false;

            string line = reader.ReadLine();
            if (line == null) return false;

            while (line != null && line.Length == 0)
                line = reader.ReadLine();
            if (line == null) return false;

            if (line.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase))
            {
                usedContentLength = true;
                int contentLength = 0;
                int.TryParse(line.Substring("Content-Length:".Length).Trim(), out contentLength);

                // 消费其余 header 行直至空行
                string header;
                while ((header = reader.ReadLine()) != null && header.Length > 0) { }

                if (contentLength <= 0)
                {
                    body = string.Empty;
                    return true;
                }

                // 按 UTF-8 字符安全读取（对于 ASCII/JSON 字节数与 char 数在纯 UTF-8 文本流下用缓冲读取）
                var sb = new StringBuilder(contentLength);
                int readBytes = 0;
                char[] chBuf = new char[1];
                while (readBytes < contentLength)
                {
                    int r = reader.Read(chBuf, 0, 1);
                    if (r <= 0) break;
                    sb.Append(chBuf[0]);
                    readBytes += Encoding.UTF8.GetByteCount(chBuf, 0, 1);
                }
                body = sb.ToString();
                return true;
            }

            body = line;
            return true;
        }

        private static void WriteMessage(TextWriter writer, string json, bool useContentLength)
        {
            if (useContentLength)
            {
                int byteLen = Encoding.UTF8.GetByteCount(json);
                writer.Write("Content-Length: " + byteLen + "\r\n\r\n" + json);
            }
            else
            {
                writer.WriteLine(json);
            }
        }

        private static string HandleJsonRpc(
            string raw,
            WorkspaceIndex index,
            IReadOnlyList<string> roots,
            string dataDir)
        {
            JsonDocument doc;
            try
            {
                doc = JsonDocument.Parse(raw);
            }
            catch (JsonException ex)
            {
                return JsonSerializer.Serialize(new
                {
                    jsonrpc = "2.0",
                    id = (object)null,
                    error = new { code = -32700, message = "Parse error: " + ex.Message }
                }, JsonOpts);
            }

            using (doc)
            {
                var rootEl = doc.RootElement;
                object idObj = null;
                bool hasId = false;
                if (rootEl.TryGetProperty("id", out var idEl))
                {
                    hasId = true;
                    idObj = idEl.ValueKind switch
                    {
                        JsonValueKind.Number => idEl.TryGetInt64(out long l) ? l : idEl.GetDouble(),
                        JsonValueKind.String => idEl.GetString(),
                        JsonValueKind.Null => null,
                        _ => idEl.GetRawText()
                    };
                }

                string method = rootEl.TryGetProperty("method", out var mEl) ? mEl.GetString() : null;
                JsonElement paramsEl = rootEl.TryGetProperty("params", out var pEl) ? pEl : default;

                // Notification（无 id）：静默忽略
                if (!hasId || string.Equals(method, "notifications/initialized", StringComparison.Ordinal))
                    return null;

                switch (method)
                {
                    case "initialize":
                        return Ok(idObj, new
                        {
                            protocolVersion = ProtocolVersion,
                            capabilities = new { tools = new { } },
                            serverInfo = new { name = "mdviewer-mcp", version = CliRunner.VersionText }
                        });

                    case "ping":
                        return Ok(idObj, new { });

                    case "tools/list":
                        return Ok(idObj, new { tools = BuildToolDefinitions() });

                    case "tools/call":
                        return HandleToolCall(idObj, paramsEl, index, roots, dataDir);

                    default:
                        return Err(idObj, -32601, "Method not found: " + method);
                }
            }
        }

        private static object[] BuildToolDefinitions()
        {
            return new object[]
            {
                new
                {
                    name = "search_notes",
                    description = "在离线 Markdown 书库中检索笔记（支持正则、大小写、模糊、标签与目录范围筛选）",
                    inputSchema = new
                    {
                        type = "object",
                        properties = new Dictionary<string, object>
                        {
                            ["query"] = new { type = "string", description = "搜索关键词或正则表达式" },
                            ["tag"] = new { type = "string", description = "按标签筛选（可选）" },
                            ["root"] = new { type = "string", description = "限定搜索的书库目录（可选）" },
                            ["regex"] = new { type = "boolean", description = "启用正则匹配" },
                            ["caseSensitive"] = new { type = "boolean", description = "区分大小写" },
                            ["fuzzy"] = new { type = "boolean", description = "启用模糊子序列匹配" },
                            ["limit"] = new { type = "integer", description = "返回上限，默认 30" }
                        }
                    }
                },
                new
                {
                    name = "get_outline",
                    description = "提取指定 Markdown 文件的大纲标题、Front Matter 元数据与字数统计",
                    inputSchema = new
                    {
                        type = "object",
                        required = new[] { "path" },
                        properties = new Dictionary<string, object>
                        {
                            ["path"] = new { type = "string", description = "Markdown 文件绝对路径" },
                            ["maxLevel"] = new { type = "integer", description = "最大标题层级 1-6，默认 6" }
                        }
                    }
                },
                new
                {
                    name = "get_links",
                    description = "查询指定 Markdown 文档的正向 [[wikilink]] 双链与反向链接",
                    inputSchema = new
                    {
                        type = "object",
                        required = new[] { "path" },
                        properties = new Dictionary<string, object>
                        {
                            ["path"] = new { type = "string", description = "Markdown 文件绝对路径" },
                            ["root"] = new { type = "string", description = "书库根目录（可选）" }
                        }
                    }
                },
                new
                {
                    name = "list_tags",
                    description = "列出书库全部标签及文档计数，传入 tag 时返回该标签下的文档",
                    inputSchema = new
                    {
                        type = "object",
                        properties = new Dictionary<string, object>
                        {
                            ["root"] = new { type = "string", description = "书库根目录（可选）" },
                            ["tag"] = new { type = "string", description = "按标签过滤文档（可选）" }
                        }
                    }
                },
                new
                {
                    name = "list_tasks",
                    description = "列出书库跨文档待办任务（open / done / all）",
                    inputSchema = new
                    {
                        type = "object",
                        properties = new Dictionary<string, object>
                        {
                            ["status"] = new { type = "string", description = "open | done | all" },
                            ["query"] = new { type = "string", description = "关键词过滤（可选）" },
                            ["root"] = new { type = "string", description = "书库根目录（可选）" },
                            ["limit"] = new { type = "integer", description = "返回上限，默认 200" }
                        }
                    }
                },
                new
                {
                    name = "list_files",
                    description = "列出已索引的 Markdown / EPUB 文件元数据",
                    inputSchema = new
                    {
                        type = "object",
                        properties = new Dictionary<string, object>
                        {
                            ["query"] = new { type = "string", description = "文件名过滤词（可选）" },
                            ["root"] = new { type = "string", description = "书库根目录（可选）" },
                            ["limit"] = new { type = "integer", description = "返回上限，默认 200" }
                        }
                    }
                },
                new
                {
                    name = "read_note",
                    description = "安全读取授权书库内指定 Markdown 文件的正文（支持行号范围）",
                    inputSchema = new
                    {
                        type = "object",
                        required = new[] { "path" },
                        properties = new Dictionary<string, object>
                        {
                            ["path"] = new { type = "string", description = "授权书库内的文件绝对路径" },
                            ["startLine"] = new { type = "integer", description = "1-based 起始行（可选）" },
                            ["endLine"] = new { type = "integer", description = "1-based 结束行（可选）" }
                        }
                    }
                },
                new
                {
                    name = "create_workspace_snapshot",
                    description = "在 Agent 批量修改前拍摄全库 Copy-on-Write 快照，以便随时在 Changes 面板按块或按文件回滚",
                    inputSchema = new
                    {
                        type = "object",
                        properties = new Dictionary<string, object>
                        {
                            ["root"] = new { type = "string", description = "书库根目录（可选，默认首个授权目录）" },
                            ["label"] = new { type = "string", description = "快照备注标签（可选）" }
                        }
                    }
                }
            };
        }

        private static string HandleToolCall(
            object id,
            JsonElement paramsEl,
            WorkspaceIndex index,
            IReadOnlyList<string> defaultRoots,
            string dataDir)
        {
            if (paramsEl.ValueKind != JsonValueKind.Object)
                return Err(id, -32602, "Invalid params");

            string name = paramsEl.TryGetProperty("name", out var nEl) ? nEl.GetString() : null;
            JsonElement args = paramsEl.TryGetProperty("arguments", out var aEl) ? aEl : default;

            try
            {
                object payload = ExecuteTool(name, args, index, defaultRoots, dataDir);
                string text = JsonSerializer.Serialize(payload, JsonOpts);
                return Ok(id, new
                {
                    content = new[] { new { type = "text", text } },
                    isError = false
                });
            }
            catch (Exception ex)
            {
                return Ok(id, new
                {
                    content = new[] { new { type = "text", text = "错误：" + ex.Message } },
                    isError = true
                });
            }
        }

        private static object ExecuteTool(
            string name,
            JsonElement args,
            WorkspaceIndex index,
            IReadOnlyList<string> defaultRoots,
            string dataDir)
        {
            string GetStr(string key) => args.ValueKind == JsonValueKind.Object && args.TryGetProperty(key, out var e) && e.ValueKind == JsonValueKind.String ? e.GetString() : null;
            bool GetBool(string key) => args.ValueKind == JsonValueKind.Object && args.TryGetProperty(key, out var e) && e.ValueKind == JsonValueKind.True;
            int GetInt(string key, int def) => args.ValueKind == JsonValueKind.Object && args.TryGetProperty(key, out var e) && e.TryGetInt32(out int v) ? v : def;

            void EnsureRootIndexed(string rootArg)
            {
                if (!string.IsNullOrWhiteSpace(rootArg) && Directory.Exists(rootArg))
                {
                    index.BuildOrRefresh(new[] { Path.GetFullPath(rootArg) });
                }
                else if (index.DocumentCount == 0 && defaultRoots.Count > 0)
                {
                    index.BuildOrRefresh(defaultRoots);
                }
            }

            switch (name)
            {
                case "search_notes":
                {
                    string query = GetStr("query") ?? string.Empty;
                    string tag = GetStr("tag");
                    string root = GetStr("root");
                    bool regex = GetBool("regex");
                    bool cs = GetBool("caseSensitive");
                    bool fuzzy = GetBool("fuzzy");
                    int limit = Math.Max(1, Math.Min(200, GetInt("limit", 30)));

                    EnsureRootIndexed(root);
                    var hits = index.Search(query, new WorkspaceSearchOptions
                    {
                        Tag = tag,
                        RootPath = root,
                        UseRegex = regex,
                        CaseSensitive = cs,
                        Fuzzy = fuzzy,
                        Limit = limit
                    });
                    return new
                    {
                        count = hits.Count,
                        results = hits.Select(h => new
                        {
                            path = h.Path,
                            relativePath = h.RelativePath,
                            title = h.Title,
                            score = h.Score,
                            snippet = h.Snippet,
                            tags = h.Tags
                        })
                    };
                }

                case "get_outline":
                {
                    string path = GetStr("path");
                    if (string.IsNullOrWhiteSpace(path)) throw new ArgumentException("缺少 path 参数");
                    string full = ValidateReadablePath(path, defaultRoots);
                    int maxLevel = Math.Max(1, Math.Min(6, GetInt("maxLevel", 6)));
                    string text = TextLoader.ReadAllText(full);
                    var doc = MarkdownRenderer.Render(text, false, maxLevel);
                    return new
                    {
                        path = full,
                        frontMatter = doc.FrontMatter != null && doc.FrontMatter.Found
                            ? new { title = doc.FrontMatter.Title, tags = doc.FrontMatter.Tags, values = doc.FrontMatter.Values }
                            : null,
                        stats = doc.Stats == null ? null : new
                        {
                            words = doc.Stats.Words,
                            characters = doc.Stats.Characters,
                            lines = doc.Stats.Lines,
                            minutes = doc.Stats.Minutes
                        },
                        headings = (doc.Toc ?? new List<TocItem>()).Select(h => new { level = h.Level, id = h.Id, text = h.Text })
                    };
                }

                case "get_links":
                {
                    string path = GetStr("path");
                    if (string.IsNullOrWhiteSpace(path)) throw new ArgumentException("缺少 path 参数");
                    string root = GetStr("root");
                    string full = ValidateReadablePath(path, defaultRoots);
                    EnsureRootIndexed(root);
                    var outgoing = index.GetOutgoingLinks(full);
                    var backlinks = index.GetBacklinks(full);
                    return new
                    {
                        path = full,
                        outgoing = outgoing.Select(o => new { target = o.Target, resolvedPath = o.ResolvedPath, exists = o.Exists, snippet = o.Snippet }),
                        backlinks = backlinks.Select(b => new { path = b.Path, relativePath = b.RelativePath, title = b.Title, snippet = b.Snippet })
                    };
                }

                case "list_tags":
                {
                    string root = GetStr("root");
                    string tag = GetStr("tag");
                    EnsureRootIndexed(root);
                    if (!string.IsNullOrWhiteSpace(tag))
                    {
                        var docs = index.GetDocumentsByTag(tag);
                        return new
                        {
                            tag,
                            count = docs.Count,
                            documents = docs.Select(d => new { path = d.Path, relativePath = d.RelativePath, title = d.Title })
                        };
                    }
                    var tags = index.GetAllTags();
                    return new
                    {
                        count = tags.Count,
                        tags = tags.Select(t => new { tag = t.Tag, count = t.Count })
                    };
                }

                case "list_tasks":
                {
                    string status = (GetStr("status") ?? "open").ToLowerInvariant();
                    string query = GetStr("query");
                    string root = GetStr("root");
                    int limit = Math.Max(1, Math.Min(500, GetInt("limit", 200)));
                    EnsureRootIndexed(root);
                    var tasks = index.GetAllTasks(new WorkspaceTaskFilter { Status = status, Query = query, RootPath = root, Limit = limit });
                    return new
                    {
                        status,
                        count = tasks.Count,
                        tasks = tasks.Select(t => new { path = t.Path, relativePath = t.RelativePath, line = t.Line, done = t.Done, text = t.Text })
                    };
                }

                case "list_files":
                {
                    string query = GetStr("query");
                    string root = GetStr("root");
                    int limit = Math.Max(1, Math.Min(2000, GetInt("limit", 200)));
                    EnsureRootIndexed(root);
                    var files = index.ListFiles(query, limit);
                    return new
                    {
                        count = files.Count,
                        files = files.Select(f => new
                        {
                            path = f.Path,
                            relativePath = f.RelativePath,
                            title = f.Title,
                            tags = f.Tags,
                            headingCount = f.Headings?.Count ?? 0,
                            taskCount = f.Tasks?.Count ?? 0
                        })
                    };
                }

                case "read_note":
                {
                    string path = GetStr("path");
                    if (string.IsNullOrWhiteSpace(path)) throw new ArgumentException("缺少 path 参数");
                    string full = ValidateReadablePath(path, defaultRoots);
                    string content = TextLoader.ReadAllText(full);
                    string[] lines = content.Replace("\r\n", "\n").Split('\n');
                    int start = Math.Max(1, GetInt("startLine", 1));
                    int end = Math.Min(lines.Length, GetInt("endLine", lines.Length));
                    if (end < start) end = start;
                    string slice = string.Join("\n", lines.Skip(start - 1).Take(end - start + 1));
                    return new
                    {
                        path = full,
                        totalLines = lines.Length,
                        startLine = start,
                        endLine = end,
                        content = slice
                    };
                }

                case "create_workspace_snapshot":
                {
                    string root = GetStr("root");
                    if (string.IsNullOrWhiteSpace(root))
                        root = defaultRoots.FirstOrDefault();
                    if (string.IsNullOrWhiteSpace(root) || !Directory.Exists(root))
                        throw new ArgumentException("未指定有效书库根目录");

                    string label = GetStr("label") ?? "MCP Agent 编辑前快照";
                    var session = WorkspaceSnapshotStore.Capture(dataDir, root, WorkspaceSnapshotStore.ReasonAgent, label);
                    if (session == null) throw new InvalidOperationException("拍摄全库快照失败");
                    return new
                    {
                        id = session.Id,
                        rootPath = session.RootPath,
                        timestamp = session.Timestamp,
                        reason = session.Reason,
                        label = session.Label,
                        fileCount = session.FileCount,
                        totalBytes = session.TotalBytes
                    };
                }

                default:
                    throw new ArgumentException("未知工具：" + name);
            }
        }

        private static string ValidateReadablePath(string path, IReadOnlyList<string> authorizedRoots)
        {
            string full = Path.GetFullPath(path.Trim().Trim('"'));
            if (!File.Exists(full)) throw new FileNotFoundException("文件不存在：" + full);

            if (authorizedRoots != null && authorizedRoots.Count > 0)
            {
                bool allowed = authorizedRoots.Any(r => ImagePathResolver.IsUnderRoot(full, r));
                if (!allowed)
                    throw new UnauthorizedAccessException("路径不在授权书库目录内，已拒绝读取：" + full);
            }
            return full;
        }

        private static string Ok(object id, object result)
        {
            return JsonSerializer.Serialize(new { jsonrpc = "2.0", id, result }, JsonOpts);
        }

        private static string Err(object id, int code, string message)
        {
            return JsonSerializer.Serialize(new { jsonrpc = "2.0", id, error = new { code, message } }, JsonOpts);
        }
    }
}

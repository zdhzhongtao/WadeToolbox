using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace DuckLens.Core.Persistence
{
    /// <summary>会话中保存的单个挂接文件条目（别名、工作表、全文本与编码策略一并保留）。</summary>
    public sealed class SessionFileEntry
    {
        public string FilePath { get; set; } = string.Empty;
        public string Alias { get; set; } = string.Empty;
        public string SheetName { get; set; } = string.Empty;
        public bool AllText { get; set; } = true;
        public string EncodingName { get; set; } = "auto";

        [JsonIgnore]
        public bool FileExists => !string.IsNullOrWhiteSpace(FilePath) && File.Exists(FilePath);
    }

    /// <summary>会话中保存的 SQL 标签页。</summary>
    public sealed class SessionSqlTab
    {
        public string Title { get; set; } = string.Empty;
        public string Sql { get; set; } = string.Empty;
    }

    /// <summary>
    /// `.ducklens.json` 工作区会话：保存“当前挂接的一组文件 + 多个 SQL 标签页”，
    /// 下次打开时按原别名/工作表/读取模式恢复。
    /// </summary>
    public sealed class WorkspaceSession
    {
        public const int CurrentVersion = 1;

        private static readonly JsonSerializerOptions JsonOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
            DefaultIgnoreCondition = JsonIgnoreCondition.Never,
            PropertyNameCaseInsensitive = true
        };

        public int Version { get; set; } = CurrentVersion;
        public DateTime SavedAt { get; set; } = DateTime.Now;
        public List<SessionFileEntry> Files { get; set; } = new List<SessionFileEntry>();
        public List<SessionSqlTab> Tabs { get; set; } = new List<SessionSqlTab>();
        public int SelectedTabIndex { get; set; }

        /// <summary>从当前会话的挂接表与 UI 标签页抓取快照。</summary>
        public static WorkspaceSession Capture(
            IEnumerable<AttachedTable> tables,
            IEnumerable<SessionSqlTab> tabs,
            int selectedTabIndex)
        {
            var session = new WorkspaceSession
            {
                SavedAt = DateTime.Now
            };

            if (tables != null)
            {
                foreach (var t in tables)
                {
                    if (t == null || string.IsNullOrWhiteSpace(t.FilePath)) continue;
                    session.Files.Add(new SessionFileEntry
                    {
                        FilePath = t.FilePath,
                        Alias = t.Alias ?? string.Empty,
                        SheetName = string.IsNullOrWhiteSpace(t.SheetName) ? null : t.SheetName,
                        AllText = t.AllText,
                        EncodingName = string.IsNullOrWhiteSpace(t.EncodingName) ? "auto" : t.EncodingName
                    });
                }
            }

            if (tabs != null)
            {
                foreach (var tab in tabs)
                {
                    if (tab == null) continue;
                    session.Tabs.Add(new SessionSqlTab
                    {
                        Title = tab.Title ?? string.Empty,
                        Sql = tab.Sql ?? string.Empty
                    });
                }
            }

            session.SelectedTabIndex = session.Tabs.Count == 0
                ? 0
                : Math.Max(0, Math.Min(selectedTabIndex, session.Tabs.Count - 1));
            return session;
        }

        public void Save(string path)
        {
            if (string.IsNullOrWhiteSpace(path))
                throw new FriendlyException("请选择要保存的会话文件路径。");

            Version = CurrentVersion;
            SavedAt = DateTime.Now;

            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

            string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                string json = JsonSerializer.Serialize(this, JsonOptions);
                File.WriteAllText(tmp, json, new UTF8Encoding(false));
                // 不用 AtomicFile：会话文件由用户自选路径，避免在旁边额外生成 .bak 干扰
                File.Move(tmp, path, true);
            }
            catch
            {
                try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
                throw;
            }
        }

        /// <summary>读取并校验会话文件；任何格式问题都以中文 FriendlyException 返回。</summary>
        public static WorkspaceSession Load(string path)
        {
            if (string.IsNullOrWhiteSpace(path))
                throw new FriendlyException("请选择要打开的会话文件。");
            if (!File.Exists(path))
                throw new FriendlyException("会话文件不存在：" + path);

            string text;
            try
            {
                text = File.ReadAllText(path, Encoding.UTF8);
            }
            catch (Exception ex)
            {
                throw new FriendlyException("无法读取会话文件：" + ex.Message);
            }

            if (string.IsNullOrWhiteSpace(text))
                throw new FriendlyException("会话文件为空：" + path);

            WorkspaceSession session;
            try
            {
                session = JsonSerializer.Deserialize<WorkspaceSession>(text, JsonOptions);
            }
            catch (JsonException ex)
            {
                throw new FriendlyException("会话文件不是有效的 DuckLens 会话 JSON：" + ex.Message);
            }
            catch (NotSupportedException ex)
            {
                throw new FriendlyException("会话文件格式不受支持：" + ex.Message);
            }

            if (session == null)
                throw new FriendlyException("会话文件内容无效：" + path);
            if (session.Version > CurrentVersion)
                throw new FriendlyException($"会话文件版本（v{session.Version}）高于当前 DuckLens 支持的版本（v{CurrentVersion}），请升级后再打开。");

            session.Files = (session.Files ?? new List<SessionFileEntry>())
                .Where(f => f != null && !string.IsNullOrWhiteSpace(f.FilePath))
                .ToList();
            foreach (var f in session.Files)
            {
                f.FilePath = f.FilePath.Trim();
                f.Alias = (f.Alias ?? string.Empty).Trim();
                f.SheetName = string.IsNullOrWhiteSpace(f.SheetName) ? null : f.SheetName.Trim();
                f.EncodingName = string.IsNullOrWhiteSpace(f.EncodingName) ? "auto" : f.EncodingName.Trim();
            }
            session.Tabs = (session.Tabs ?? new List<SessionSqlTab>())
                .Where(t => t != null)
                .Select(t => new SessionSqlTab { Title = (t.Title ?? string.Empty).Trim(), Sql = t.Sql ?? string.Empty })
                .ToList();

            if (session.Files.Count == 0 && session.Tabs.Count == 0)
                throw new FriendlyException("会话文件中没有可恢复的挂接文件或 SQL 标签页。");

            session.Version = CurrentVersion;
            session.SelectedTabIndex = session.Tabs.Count == 0
                ? 0
                : Math.Max(0, Math.Min(session.SelectedTabIndex, session.Tabs.Count - 1));
            return session;
        }
    }
}

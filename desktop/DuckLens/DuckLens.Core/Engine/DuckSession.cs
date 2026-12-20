using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using DuckDB.NET.Data;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 管理单个本地纯离线 DuckDB 会话（内存数据库 + 可选磁盘溢出目录）。
    /// 启动即显式禁用扩展自动联网下载，严守离线零联网铁律。
    /// </summary>
    public sealed class DuckSession : IDisposable
    {
        private readonly string _tempDir;
        private readonly string _spillDir;
        private readonly object _stateGate = new object();
        private readonly SemaphoreSlim _opGate = new SemaphoreSlim(1, 1);
        private readonly List<AttachedTable> _tables = new List<AttachedTable>();
        private DuckDBConnection _connection;
        private volatile bool _disposed;
        private readonly HashSet<string> _executedPreStatements = new HashSet<string>(StringComparer.Ordinal);

        /// <summary>
        /// 获取底层 DuckDB 连接的独占操作权。同一连接上的挂接/重挂/移除/清空/查询/画像/导出
        /// 必须全部经过该闸门串行执行，避免并发访问原生连接导致崩溃或状态错乱。
        /// </summary>
        public IDisposable AcquireOperation(CancellationToken ct = default)
        {
            ThrowIfDisposed();
            _opGate.Wait(ct);
            try
            {
                // 等待期间可能已被 Dispose：获取闸门后再次检查，避免访问已释放的原生连接
                ThrowIfDisposed();
            }
            catch
            {
                _opGate.Release();
                throw;
            }
            return new OperationLease(_opGate);
        }

        /// <summary>记录/查询已在本会话成功执行的前置语句，避免导出/重复执行时再次 CREATE TEMP TABLE 报已存在。</summary>
        public bool HasExecutedPreStatement(string sql) =>
            !string.IsNullOrWhiteSpace(sql) && _executedPreStatements.Contains(sql.Trim());

        public void RememberExecutedPreStatement(string sql)
        {
            if (!string.IsNullOrWhiteSpace(sql)) _executedPreStatements.Add(sql.Trim());
        }

        private sealed class OperationLease : IDisposable
        {
            private SemaphoreSlim _gate;
            public OperationLease(SemaphoreSlim gate) { _gate = gate; }
            public void Dispose()
            {
                Interlocked.Exchange(ref _gate, null)?.Release();
            }
        }

        public DuckSession(string tempDir = null)
        {
            _tempDir = string.IsNullOrWhiteSpace(tempDir)
                ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "WadeToolbox", "DuckLens", "temp")
                : tempDir;
            _spillDir = Path.Combine(_tempDir, "spill");
            Directory.CreateDirectory(_spillDir);

            _connection = new DuckDBConnection("Data Source=:memory:");
            _connection.Open();
            ConfigureOfflineSafety();
        }

        public string TempDir => _tempDir;

        internal DuckDBConnection Connection => _connection;

        public IReadOnlyList<AttachedTable> Tables
        {
            get
            {
                lock (_stateGate) return _tables.ToList();
            }
        }

        public AttachedTable GetTable(string alias)
        {
            lock (_stateGate)
                return _tables.FirstOrDefault(t => string.Equals(t.Alias, alias, StringComparison.OrdinalIgnoreCase));
        }

        private void ConfigureOfflineSafety()
        {
            using (var cmd = _connection.CreateCommand())
            {
                // 彻底禁用任何运行期自动安装或联网下载 DuckDB 扩展的行为
                cmd.CommandText =
                    "SET autoinstall_known_extensions = false; " +
                    "SET autoload_known_extensions = false; " +
                    "SET temp_directory = " + SqlIdentifier.QuoteFilePath(_spillDir) + ";";
                cmd.ExecuteNonQuery();
            }
        }

        public AttachedTable AttachFile(
            string filePath,
            AttachOptions options = null,
            Action<string> onStatus = null,
            CancellationToken ct = default,
            IEnumerable<string> reservedAliases = null)
        {
            using (AcquireOperation(ct))
            {
                AttachOptions opt = options ?? new AttachOptions();
                string alias;
                lock (_stateGate)
                {
                    alias = AliasAllocator.AllocateNext(_tables.Select(t => t.Alias), opt.PreferredAlias, reservedAliases);
                }

                var table = FileLoader.Load(_connection, alias, filePath, _tempDir, opt, onStatus, ct);
                lock (_stateGate)
                {
                    _tables.Add(table);
                }
                return table;
            }
        }

        public AttachedTable Reattach(
            string alias,
            bool allText,
            string encodingName = null,
            Action<string> onStatus = null,
            CancellationToken ct = default)
        {
            using (AcquireOperation(ct))
            {
                AttachedTable existing = GetTable(alias);
                if (existing == null)
                    throw new FriendlyException("找不到已挂接的表：" + alias);

                string oldTemp = existing.BackingTempFile;
                var opt = new AttachOptions
                {
                    AllText = allText,
                    EncodingName = string.IsNullOrWhiteSpace(encodingName) ? existing.EncodingName : encodingName,
                    SheetName = existing.SheetName,
                    PreferredAlias = existing.Alias
                };

                // 若之前已自动探测出编码，且用户没指定新编码，保留 auto 以重新验证或使用传入的编码
                if (string.IsNullOrWhiteSpace(encodingName) && existing.Format != SourceFormat.Excel)
                    opt.EncodingName = existing.EncodingName == "n/a" ? "auto" : existing.EncodingName;

                AttachedTable reloaded;
                try
                {
                    reloaded = FileLoader.Load(_connection, existing.Alias, existing.FilePath, _tempDir, opt, onStatus, ct);
                }
                catch
                {
                    // 重挂失败时 FileLoader 可能已 DROP 旧对象：尝试按原参数恢复原表；
                    // 恢复不了则从会话中移除该项，避免左侧留下打不开的“幽灵表”。
                    if (!ObjectExists(existing.Alias))
                    {
                        if (!TryRestoreOldTable(existing, oldTemp))
                        {
                            lock (_stateGate)
                            {
                                int oldIdx = _tables.FindIndex(t => string.Equals(t.Alias, alias, StringComparison.OrdinalIgnoreCase));
                                if (oldIdx >= 0) _tables.RemoveAt(oldIdx);
                            }
                        }
                    }
                    throw;
                }

                lock (_stateGate)
                {
                    int idx = _tables.FindIndex(t => string.Equals(t.Alias, alias, StringComparison.OrdinalIgnoreCase));
                    if (idx >= 0) _tables[idx] = reloaded;
                    else _tables.Add(reloaded);
                }

                if (!string.IsNullOrEmpty(oldTemp) && !string.Equals(oldTemp, reloaded.BackingTempFile, StringComparison.OrdinalIgnoreCase))
                    TryDeleteFile(oldTemp);

                return reloaded;
            }
        }

        private bool ObjectExists(string alias)
        {
            try
            {
                using (var cmd = _connection.CreateCommand())
                {
                    cmd.CommandText =
                        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'main' AND table_name = "
                        + SqlIdentifier.QuoteLiteral(alias);
                    object scalar = cmd.ExecuteScalar();
                    return scalar != null && scalar != DBNull.Value && Convert.ToInt64(scalar) > 0;
                }
            }
            catch
            {
                return false;
            }
        }

        private bool TryRestoreOldTable(AttachedTable existing, string oldTemp)
        {
            try
            {
                var restoreOpt = new AttachOptions
                {
                    AllText = existing.AllText,
                    EncodingName = existing.Format == SourceFormat.Excel
                        ? existing.EncodingName
                        : (string.IsNullOrWhiteSpace(existing.EncodingName) || existing.EncodingName == "n/a"
                            ? "auto"
                            : existing.EncodingName),
                    SheetName = existing.SheetName,
                    PreferredAlias = existing.Alias
                };
                var restored = FileLoader.Load(
                    _connection, existing.Alias, existing.FilePath, _tempDir, restoreOpt, null, CancellationToken.None);
                lock (_stateGate)
                {
                    int idx = _tables.FindIndex(t => string.Equals(t.Alias, existing.Alias, StringComparison.OrdinalIgnoreCase));
                    if (idx >= 0) _tables[idx] = restored;
                    else _tables.Add(restored);
                }
                if (!string.IsNullOrEmpty(oldTemp) && !string.Equals(oldTemp, restored.BackingTempFile, StringComparison.OrdinalIgnoreCase))
                    TryDeleteFile(oldTemp);
                return true;
            }
            catch
            {
                return false;
            }
        }

        public bool Detach(string alias)
        {
            using (AcquireOperation())
            {
                return DetachCore(alias);
            }
        }

        private bool DetachCore(string alias)
        {
            ThrowIfDisposed();
            AttachedTable removed = null;
            lock (_stateGate)
            {
                int idx = _tables.FindIndex(t => string.Equals(t.Alias, alias, StringComparison.OrdinalIgnoreCase));
                if (idx >= 0)
                {
                    removed = _tables[idx];
                    _tables.RemoveAt(idx);
                }
            }
            if (removed == null) return false;

            string q = SqlIdentifier.Quote(removed.Alias);
            using (var cmd = _connection.CreateCommand())
            {
                cmd.CommandText = removed.IsMaterializedTable
                    ? $"DROP TABLE IF EXISTS {q};"
                    : $"DROP VIEW IF EXISTS {q};";
                try { cmd.ExecuteNonQuery(); } catch { }
            }

            if (!string.IsNullOrEmpty(removed.BackingTempFile))
                TryDeleteFile(removed.BackingTempFile);
            return true;
        }

        public void ClearAll()
        {
            using (AcquireOperation())
            {
                var aliases = Tables.Select(t => t.Alias).ToList();
                foreach (var alias in aliases) DetachCore(alias);
                _executedPreStatements.Clear();
            }
        }

        public DuckDBConnection CreateExportQueryConnection()
        {
            // DuckDB 同一进程共享内存数据需复用同一连接；调用方通过 QueryRunner 串行控制
            ThrowIfDisposed();
            return _connection;
        }

        private void ThrowIfDisposed()
        {
            if (_disposed) throw new ObjectDisposedException(nameof(DuckSession));
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;

            List<string> tempFiles;
            lock (_stateGate)
            {
                tempFiles = _tables.Select(t => t.BackingTempFile).Where(p => !string.IsNullOrEmpty(p)).ToList();
                _tables.Clear();
            }

            // 与正在执行的查询串行化：若仍有操作持有闸门，则绝不释放原生连接（避免并发访问导致进程崩溃），
            // 连接留给进程退出时由操作系统回收；仅清理临时文件。
            bool acquired = false;
            try { acquired = _opGate.Wait(5000); } catch { }
            if (acquired)
            {
                try
                {
                    try { _connection?.Dispose(); } catch { }
                    _connection = null;
                }
                finally
                {
                    try { _opGate.Release(); } catch { }
                }
            }

            foreach (var f in tempFiles) TryDeleteFile(f);
        }

        public static void CleanTempDirectory(string tempDir, bool includeStaleRelays = false)
        {
            if (string.IsNullOrWhiteSpace(tempDir) || !Directory.Exists(tempDir)) return;
            try
            {
                // 仅清理超过 24 小时的陈旧临时文件，避免第二个实例退出时删掉正在运行实例的转码 CSV
                DateTime cutoff = DateTime.UtcNow.AddHours(-24);
                foreach (var file in Directory.GetFiles(tempDir, "csv_*.csv"))
                {
                    try
                    {
                        if (File.GetLastWriteTimeUtc(file) < cutoff)
                            TryDeleteFile(file);
                    }
                    catch { }
                }
                if (includeStaleRelays)
                {
                    foreach (var file in Directory.GetFiles(tempDir, "relay_*.csv"))
                    {
                        try
                        {
                            if (File.GetLastWriteTimeUtc(file) < cutoff)
                                TryDeleteFile(file);
                        }
                        catch { }
                    }
                }
                string spillDir = Path.Combine(tempDir, "spill");
                if (Directory.Exists(spillDir))
                {
                    foreach (var file in Directory.GetFiles(spillDir))
                    {
                        try
                        {
                            if (File.GetLastWriteTimeUtc(file) < cutoff)
                                TryDeleteFile(file);
                        }
                        catch { }
                    }
                }
            }
            catch { }
        }

        private static void TryDeleteFile(string path)
        {
            try { if (File.Exists(path)) File.Delete(path); } catch { }
        }
    }
}

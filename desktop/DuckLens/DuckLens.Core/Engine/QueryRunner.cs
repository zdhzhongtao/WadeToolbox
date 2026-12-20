using System;
using System.Collections.Generic;
using System.Data;
using System.Diagnostics;
using System.Threading;
using DuckDB.NET.Data;
using DuckLens.Core.Analysis;
using DuckLens.Core.Export;

namespace DuckLens.Core.Engine
{
    /// <summary>
    /// 分页查询执行器 + 流式导出执行器，支持随时通过 CancellationToken 中断慢查询。
    /// </summary>
    public sealed class QueryRunner
    {
        private readonly DuckSession _session;

        public QueryRunner(DuckSession session)
        {
            _session = session ?? throw new ArgumentNullException(nameof(session));
        }

        public QueryResultPage ExecutePage(string sql, int pageIndex = 0, int pageSize = 2000, CancellationToken ct = default, long? knownTotalRows = null)
        {
            if (string.IsNullOrWhiteSpace(sql))
                throw new FriendlyException("请输入要执行的 SQL 语句。");

            int safePageSize = pageSize <= 0 ? 2000 : Math.Min(pageSize, 50000);
            int safePageIndex = Math.Max(0, pageIndex);
            var sw = Stopwatch.StartNew();

            var statements = SqlScriptHelper.SplitStatements(sql);
            if (statements.Count == 0)
                throw new FriendlyException("未找到可执行的 SQL 语句（请勿只包含注释）。");

            using (_session.AcquireOperation(ct))
            {
                var conn = _session.Connection;
                using (var cmd = conn.CreateCommand())
                using (ct.Register(() => { try { cmd.Cancel(); } catch { } }))
                {
                    try
                    {
                        // 先执行前面多条预处理语句（如 CREATE TEMP VIEW / SET）；
                        // 翻页时（pageIndex > 0）跳过前置语句，复用首页已在同一连接中创建好的临时对象，
                        // 避免 CREATE TEMP TABLE 等非幂等语句在翻页时重复执行报“已存在”
                        bool runPreStatements = safePageIndex == 0;
                        int preStatementCount = runPreStatements ? statements.Count - 1 : 0;
                        if (runPreStatements)
                        {
                            for (int i = 0; i < statements.Count - 1; i++)
                            {
                                ct.ThrowIfCancellationRequested();
                                if (_session.HasExecutedPreStatement(statements[i])) continue;
                                cmd.CommandText = statements[i];
                                cmd.ExecuteNonQuery();
                                _session.RememberExecutedPreStatement(statements[i]);
                            }
                        }

                        string finalSql = statements[statements.Count - 1].Trim();
                        ct.ThrowIfCancellationRequested();

                        if (!SqlScriptHelper.IsResultSetQuery(finalSql))
                        {
                            cmd.CommandText = finalSql;
                            int affected = cmd.ExecuteNonQuery();
                            sw.Stop();
                            return new QueryResultPage
                            {
                                Sql = finalSql,
                                IsSelectLike = false,
                                AffectedRows = affected,
                                PreStatementCount = statements.Count - 1,
                                Elapsed = sw.Elapsed,
                                PageIndex = 0,
                                PageSize = safePageSize,
                                Message = affected >= 0 ? $"执行成功，影响 {affected:N0} 行。" : "执行成功。"
                            };
                        }

                        bool canWrap = SqlScriptHelper.CanWrapAsSubquery(finalSql);
                        long totalRows = knownTotalRows.HasValue && knownTotalRows.Value >= 0 ? knownTotalRows.Value : -1;
                        long offset = (long)safePageIndex * safePageSize;
                        bool needCountBefore = false;

                        if (canWrap)
                        {
                            if (totalRows >= 0)
                            {
                                int maxPageKnown = totalRows <= 0 ? 0 : (int)((totalRows - 1) / safePageSize);
                                if (safePageIndex > maxPageKnown)
                                {
                                    safePageIndex = maxPageKnown;
                                    offset = (long)safePageIndex * safePageSize;
                                }
                            }
                            else if (safePageIndex > 0)
                            {
                                needCountBefore = true;
                            }

                            if (needCountBefore)
                            {
                                cmd.CommandText = $"SELECT COUNT(*) FROM (\n{finalSql}\n) AS __dl_cnt";
                                object scalar = cmd.ExecuteScalar();
                                totalRows = scalar == null || scalar == DBNull.Value ? 0L : Convert.ToInt64(scalar);

                                int maxPage = totalRows <= 0 ? 0 : (int)((totalRows - 1) / safePageSize);
                                if (safePageIndex > maxPage)
                                {
                                    safePageIndex = maxPage;
                                    offset = (long)safePageIndex * safePageSize;
                                }
                            }
                        }

                        bool probeFirstPage = canWrap && safePageIndex == 0 && totalRows < 0;
                        if (canWrap)
                        {
                            // 首页多取 1 行探测是否还有下一页：没有更多行时总数=已读行数，省去一次完整 COUNT 查询
                            long fetch = probeFirstPage ? safePageSize + 1L : safePageSize;
                            cmd.CommandText = $"SELECT * FROM (\n{finalSql}\n) AS __dl_page LIMIT {fetch} OFFSET {offset}";
                        }
                        else
                        {
                            // DESCRIBE / SUMMARIZE / SHOW / PRAGMA / EXPLAIN 等不适合包裹为子查询的语句直接执行并按页截取
                            cmd.CommandText = finalSql;
                        }

                        var result = new QueryResultPage
                        {
                            Sql = finalSql,
                            IsSelectLike = true,
                            TotalRows = totalRows >= 0 ? totalRows : 0,
                            PageIndex = safePageIndex,
                            PageSize = safePageSize,
                            PreStatementCount = preStatementCount
                        };

                        bool hasMoreThanPage = false;
                        using (var reader = cmd.ExecuteReader())
                        {
                            int fieldCount = reader.FieldCount;
                            var rawNames = new string[fieldCount];
                            for (int c = 0; c < fieldCount; c++) rawNames[c] = reader.GetName(c);
                            var dedupNames = SqlIdentifier.DeduplicateColumnNames(rawNames);

                            for (int c = 0; c < fieldCount; c++)
                            {
                                result.Columns.Add(new ColumnInfo
                                {
                                    Name = dedupNames[c],
                                    DataType = SafeTypeName(reader, c)
                                });
                            }

                            if (canWrap)
                            {
                                while (reader.Read())
                                {
                                    if ((result.Rows.Count & 0xFF) == 0) ct.ThrowIfCancellationRequested();
                                    if (result.Rows.Count >= safePageSize)
                                    {
                                        hasMoreThanPage = true;
                                        break;
                                    }
                                    result.Rows.Add(ReadFormattedRow(reader, fieldCount));
                                }
                            }
                            else
                            {
                                long rowIdx = 0;
                                while (reader.Read())
                                {
                                    if ((rowIdx & 0xFF) == 0) ct.ThrowIfCancellationRequested();
                                    if (rowIdx >= offset && result.Rows.Count < safePageSize)
                                        result.Rows.Add(ReadFormattedRow(reader, fieldCount));
                                    rowIdx++;
                                }
                                result.TotalRows = rowIdx;
                            }
                        }

                        if (canWrap)
                        {
                            if (probeFirstPage)
                            {
                                if (!hasMoreThanPage)
                                {
                                    totalRows = result.Rows.Count;
                                }
                                else
                                {
                                    using (var countCmd = conn.CreateCommand())
                                    using (ct.Register(() => { try { countCmd.Cancel(); } catch { } }))
                                    {
                                        countCmd.CommandText = $"SELECT COUNT(*) FROM (\n{finalSql}\n) AS __dl_cnt";
                                        object scalar = countCmd.ExecuteScalar();
                                        totalRows = scalar == null || scalar == DBNull.Value ? 0L : Convert.ToInt64(scalar);
                                    }
                                }
                            }
                            result.TotalRows = Math.Max(0, totalRows);
                        }

                        sw.Stop();
                        result.Elapsed = sw.Elapsed;
                        return result;
                    }
                    catch (OperationCanceledException)
                    {
                        throw;
                    }
                    catch (Exception ex) when (ct.IsCancellationRequested || IsInterruptException(ex))
                    {
                        throw new OperationCanceledException("查询已取消。", ex, ct);
                    }
                    catch (Exception ex)
                    {
                        throw new FriendlyException(FormatDuckError(ex), ex);
                    }
                }
            }
        }

        public ColumnProfile ProfileColumn(string tableAlias, string columnName, string dataType, int topN = 10, CancellationToken ct = default)
        {
            try
            {
                using (_session.AcquireOperation(ct))
                {
                    return ColumnProfiler.Profile(_session.Connection, tableAlias, columnName, dataType, topN, ct);
                }
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (Exception ex) when (ct.IsCancellationRequested || IsInterruptException(ex))
            {
                throw new OperationCanceledException("画像分析已取消。", ex, ct);
            }
            catch (Exception ex)
            {
                throw new FriendlyException(FormatDuckError(ex), ex);
            }
        }

        /// <summary>流式导出为 UTF-8 BOM CSV（不把结果集全部装入内存）。</summary>
        public string ExportToCsv(
            string sql,
            string targetPath,
            bool ensureUnique = true,
            bool shieldFormulas = true,
            Action<long> onProgress = null,
            CancellationToken ct = default)
        {
            return ExecuteForStream(sql, reader =>
                CsvBomExporter.ExportReader(reader, targetPath, ensureUnique, shieldFormulas, onProgress, ct), ct);
        }

        /// <summary>流式导出为 .xlsx（MiniExcel 直接消费 IDataReader）。</summary>
        public string ExportToXlsx(
            string sql,
            string targetPath,
            bool ensureUnique = true,
            string sheetName = "查询结果",
            Action<long> onProgress = null,
            CancellationToken ct = default)
        {
            return ExecuteForStream(sql, reader =>
                XlsxExporter.ExportReader(reader, targetPath, ensureUnique, sheetName, onProgress, ct), ct);
        }

        private T ExecuteForStream<T>(string sql, Func<IDataReader, T> consumer, CancellationToken ct)
        {
            var statements = SqlScriptHelper.SplitStatements(sql);
            if (statements.Count == 0)
                throw new FriendlyException("没有可导出的 SQL 查询。");

            using (_session.AcquireOperation(ct))
            {
                var conn = _session.Connection;
                using (var cmd = conn.CreateCommand())
                using (ct.Register(() => { try { cmd.Cancel(); } catch { } }))
                {
                try
                {
                    for (int i = 0; i < statements.Count - 1; i++)
                    {
                        ct.ThrowIfCancellationRequested();
                        if (_session.HasExecutedPreStatement(statements[i])) continue;
                        cmd.CommandText = statements[i];
                        cmd.ExecuteNonQuery();
                        _session.RememberExecutedPreStatement(statements[i]);
                    }

                    string finalSql = statements[statements.Count - 1].Trim();
                    if (!SqlScriptHelper.IsResultSetQuery(finalSql))
                        throw new FriendlyException("最后一条语句不返回结果集，无法导出。请让查询以 SELECT / WITH 等查询语句结尾。");
                    cmd.CommandText = finalSql;
                    using (var reader = cmd.ExecuteReader())
                    {
                        return consumer(reader);
                    }
                }
                catch (OperationCanceledException)
                {
                    throw;
                }
                catch (FriendlyException)
                {
                    throw;
                }
                catch (Exception ex) when (ct.IsCancellationRequested || IsInterruptException(ex))
                {
                    throw new OperationCanceledException("导出已取消。", ex, ct);
                }
                catch (Exception ex)
                {
                    throw new FriendlyException(FormatDuckError(ex), ex);
                }
            }
            }
        }

        private static string[] ReadFormattedRow(IDataReader reader, int fieldCount)
        {
            var row = new string[fieldCount];
            for (int c = 0; c < fieldCount; c++)
                row[c] = reader.IsDBNull(c) ? null : ValueFormatter.FormatCell(reader.GetValue(c));
            return row;
        }

        private static string SafeTypeName(IDataReader reader, int ordinal)
        {
            try { return reader.GetDataTypeName(ordinal) ?? "VARCHAR"; }
            catch { return "VARCHAR"; }
        }

        private static bool IsInterruptException(Exception ex)
        {
            string msg = ex?.Message ?? string.Empty;
            return msg.IndexOf("INTERRUPT", StringComparison.OrdinalIgnoreCase) >= 0
                   || msg.IndexOf("Interrupted", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        public static string FormatDuckError(Exception ex)
        {
            string raw = ex?.Message ?? "未知错误";
            string hint = string.Empty;
            if (raw.IndexOf("Catalog Error", StringComparison.OrdinalIgnoreCase) >= 0
                && raw.IndexOf("does not exist", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                hint = "【提示】找不到指定的表或视图，请检查左侧表别名（如 t1 / t2）。\n";
            }
            else if (raw.IndexOf("Binder Error", StringComparison.OrdinalIgnoreCase) >= 0
                     && raw.IndexOf("not found", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                hint = "【提示】列名不存在，中文或含空格的列名请用双引号包裹，例如 \"物料编码\"。\n";
            }
            else if (raw.IndexOf("Parser Error", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                hint = "【提示】SQL 语法有误，请核对引号、括号及关键字。\n";
            }
            else if (raw.IndexOf("Conversion Error", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                hint = "【提示】类型转换失败，建议改用 TRY_CAST(列名 AS DOUBLE/BIGINT)。\n";
            }
            return hint + raw;
        }
    }
}

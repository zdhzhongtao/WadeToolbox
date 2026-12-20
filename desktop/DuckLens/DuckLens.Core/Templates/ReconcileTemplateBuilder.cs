using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using DuckLens.Core.Engine;

namespace DuckLens.Core.Templates
{
    /// <summary>内置高频排障与财务对账 SQL 模板生成器。</summary>
    public static class ReconcileTemplateBuilder
    {
        public static string PreviewTop(AttachedTable table, int limit = 100)
        {
            string alias = SqlIdentifier.QuoteIfNeeded(table.Alias);
            return $"-- 预览 {table.DisplayName}（前 {limit} 行）\r\nSELECT *\r\nFROM {alias}\r\nLIMIT {limit};";
        }

        public static string SummarizeTable(AttachedTable table)
        {
            string alias = SqlIdentifier.QuoteIfNeeded(table.Alias);
            return $"-- 表概况统计：{table.DisplayName}\r\nSUMMARIZE SELECT * FROM {alias};";
        }

        /// <summary>主键重复检测。</summary>
        public static string DuplicateKeys(AttachedTable table, IList<string> keyColumns)
        {
            string alias = SqlIdentifier.QuoteIfNeeded(table.Alias);
            var keys = NormalizeKeys(table, keyColumns);
            string keyExpr = string.Join(", ", keys.Select(SqlIdentifier.QuoteIfNeeded));

            return new StringBuilder()
                .AppendLine($"-- 主键查重：{table.DisplayName}（按 {string.Join(" + ", keys)}）")
                .AppendLine($"SELECT {keyExpr}, COUNT(*) AS dup_count")
                .AppendLine($"FROM {alias}")
                .AppendLine($"GROUP BY {keyExpr}")
                .AppendLine("HAVING COUNT(*) > 1")
                .AppendLine("ORDER BY dup_count DESC;")
                .ToString();
        }

        /// <summary>双表主键差集（支持 A 有 B 无、B 有 A 无、或双向对比）。</summary>
        public static string KeyDiff(AttachedTable tableA, AttachedTable tableB, IList<string> keyColumnsA, IList<string> keyColumnsB = null, string direction = "both")
        {
            string a = SqlIdentifier.QuoteIfNeeded(tableA.Alias);
            string b = SqlIdentifier.QuoteIfNeeded(tableB.Alias);
            var keysA = NormalizeKeys(tableA, keyColumnsA);
            var keysB = (keyColumnsB != null && keyColumnsB.Count == keysA.Count)
                ? keyColumnsB
                : FindMatchingKeys(tableB, keysA);

            string joinCond = string.Join(" AND ",
                keysA.Select((k, idx) => $"a.{SqlIdentifier.QuoteIfNeeded(k)} = b.{SqlIdentifier.QuoteIfNeeded(keysB[idx])}"));
            string selectKeysA = string.Join(", ", keysA.Select(k => $"a.{SqlIdentifier.QuoteIfNeeded(k)} AS {SqlIdentifier.QuoteIfNeeded(k)}"));
            string selectKeysB = string.Join(", ", keysB.Select(k => $"b.{SqlIdentifier.QuoteIfNeeded(k)} AS {SqlIdentifier.QuoteIfNeeded(k)}"));
            string selectCoalesce = string.Join(", ",
                keysA.Select((k, idx) => $"COALESCE(a.{SqlIdentifier.QuoteIfNeeded(k)}, b.{SqlIdentifier.QuoteIfNeeded(keysB[idx])}) AS {SqlIdentifier.QuoteIfNeeded(k)}"));
            string firstKeyA = $"a.{SqlIdentifier.QuoteIfNeeded(keysA[0])}";
            string firstKeyB = $"b.{SqlIdentifier.QuoteIfNeeded(keysB[0])}";

            var sb = new StringBuilder();
            if (string.Equals(direction, "onlyA", StringComparison.OrdinalIgnoreCase))
            {
                sb.AppendLine($"-- 双表差集（仅 {tableA.Alias} 有，{tableB.Alias} 无）");
                sb.AppendLine($"SELECT {selectKeysA}");
                sb.AppendLine($"FROM {a} a");
                sb.AppendLine($"LEFT JOIN {b} b ON {joinCond}");
                sb.AppendLine($"WHERE {firstKeyB} IS NULL;");
            }
            else if (string.Equals(direction, "onlyB", StringComparison.OrdinalIgnoreCase))
            {
                sb.AppendLine($"-- 双表差集（仅 {tableB.Alias} 有，{tableA.Alias} 无）");
                sb.AppendLine($"SELECT {selectKeysB}");
                sb.AppendLine($"FROM {b} b");
                sb.AppendLine($"LEFT JOIN {a} a ON {joinCond}");
                sb.AppendLine($"WHERE {firstKeyA} IS NULL;");
            }
            else
            {
                sb.AppendLine($"-- 双表主键差集（双向：{tableA.Alias} vs {tableB.Alias}）");
                sb.AppendLine("SELECT");
                sb.AppendLine("    CASE");
                sb.AppendLine($"        WHEN {firstKeyB} IS NULL THEN '仅{tableA.Alias}有'");
                sb.AppendLine($"        WHEN {firstKeyA} IS NULL THEN '仅{tableB.Alias}有'");
                sb.AppendLine("    END AS diff_side,");
                sb.AppendLine($"    {selectCoalesce}");
                sb.AppendLine($"FROM {a} a");
                sb.AppendLine($"FULL OUTER JOIN {b} b ON {joinCond}");
                sb.AppendLine($"WHERE {firstKeyA} IS NULL OR {firstKeyB} IS NULL");
                sb.AppendLine("ORDER BY diff_side;");
            }
            return sb.ToString();
        }

        /// <summary>按维度分组汇总差异（默认 TRY_CAST 为 DECIMAL(38,6) 避免浮点误差）。</summary>
        public static string GroupSumDiff(
            AttachedTable tableA,
            AttachedTable tableB,
            IList<string> groupCols,
            string measureColA,
            string measureColB = null)
        {
            string a = SqlIdentifier.QuoteIfNeeded(tableA.Alias);
            string b = SqlIdentifier.QuoteIfNeeded(tableB.Alias);
            var groups = NormalizeKeys(tableA, groupCols);
            var groupsB = FindMatchingKeys(tableB, groups);
            string mA = string.IsNullOrWhiteSpace(measureColA) ? PickMeasureColumn(tableA) : measureColA;
            string mB = string.IsNullOrWhiteSpace(measureColB) ? FindMatchingOrPickMeasure(tableB, mA) : measureColB;

            string groupSelectA = string.Join(", ", groups.Select(SqlIdentifier.QuoteIfNeeded));
            string groupSelectB = string.Join(", ", groupsB.Select(SqlIdentifier.QuoteIfNeeded));
            string joinCond = string.Join(" AND ",
                groups.Select((g, i) => $"ga.{SqlIdentifier.QuoteIfNeeded(g)} = gb.{SqlIdentifier.QuoteIfNeeded(groupsB[i])}"));
            string coalesceSelect = string.Join(", ",
                groups.Select((g, i) => $"COALESCE(ga.{SqlIdentifier.QuoteIfNeeded(g)}, gb.{SqlIdentifier.QuoteIfNeeded(groupsB[i])}) AS {SqlIdentifier.QuoteIfNeeded(g)}"));

            string qmA = SqlIdentifier.QuoteIfNeeded(mA);
            string qmB = SqlIdentifier.QuoteIfNeeded(mB);

            return new StringBuilder()
                .AppendLine($"-- 分组汇总差异：{tableA.Alias}.{mA} vs {tableB.Alias}.{mB}")
                .AppendLine("WITH ga AS (")
                .AppendLine($"    SELECT {groupSelectA}, COUNT(*) AS cnt_a, COALESCE(SUM(TRY_CAST({qmA} AS DECIMAL(38,6))), CAST(0 AS DECIMAL(38,6))) AS sum_a")
                .AppendLine($"    FROM {a}")
                .AppendLine($"    GROUP BY {groupSelectA}")
                .AppendLine("), gb AS (")
                .AppendLine($"    SELECT {groupSelectB}, COUNT(*) AS cnt_b, COALESCE(SUM(TRY_CAST({qmB} AS DECIMAL(38,6))), CAST(0 AS DECIMAL(38,6))) AS sum_b")
                .AppendLine($"    FROM {b}")
                .AppendLine($"    GROUP BY {groupSelectB}")
                .AppendLine(")")
                .AppendLine("SELECT")
                .AppendLine($"    {coalesceSelect},")
                .AppendLine("    COALESCE(ga.cnt_a, 0) AS cnt_a,")
                .AppendLine("    COALESCE(gb.cnt_b, 0) AS cnt_b,")
                .AppendLine("    ROUND(COALESCE(ga.sum_a, CAST(0 AS DECIMAL(38,6))), 6) AS sum_a,")
                .AppendLine("    ROUND(COALESCE(gb.sum_b, CAST(0 AS DECIMAL(38,6))), 6) AS sum_b,")
                .AppendLine("    ROUND(COALESCE(ga.sum_a, CAST(0 AS DECIMAL(38,6))) - COALESCE(gb.sum_b, CAST(0 AS DECIMAL(38,6))), 6) AS diff_val")
                .AppendLine("FROM ga")
                .AppendLine($"FULL OUTER JOIN gb ON {joinCond}")
                .AppendLine("WHERE ABS(COALESCE(ga.sum_a, CAST(0 AS DECIMAL(38,6))) - COALESCE(gb.sum_b, CAST(0 AS DECIMAL(38,6)))) > 0")
                .AppendLine("   OR COALESCE(ga.cnt_a, 0) <> COALESCE(gb.cnt_b, 0)")
                .AppendLine("ORDER BY ABS(COALESCE(ga.sum_a, CAST(0 AS DECIMAL(38,6))) - COALESCE(gb.sum_b, CAST(0 AS DECIMAL(38,6)))) DESC;")
                .ToString();
        }

        /// <summary>D365 TableEntityMetadata 跨字段模糊搜索模板。</summary>
        public static string D365MetadataSearch(AttachedTable table, string keyword = "关键词")
        {
            string alias = SqlIdentifier.QuoteIfNeeded(table.Alias);
            string rawKeyword = string.IsNullOrWhiteSpace(keyword) ? "关键词" : keyword.Trim();
            // 转义 ILIKE 通配符（\ % _）与单引号，避免输入 % 或 _ 匹配全表
            string safeKeyword = rawKeyword
                .Replace("\\", "\\\\")
                .Replace("%", "\\%")
                .Replace("_", "\\_")
                .Replace("'", "''");
            var cols = table.Columns.Select(c => c.Name).ToList();
            if (cols.Count == 0)
                return $"-- D365 Metadata 模糊查：{table.DisplayName}\r\nSELECT * FROM {alias} LIMIT 100;";

            // 优先匹配常见元数据字段；若未命中则搜索全部字段
            string[] hints =
            {
                "Entity", "Table", "Field", "Name", "Label", "Display", "Schema",
                "Description", "Help", "Remark", "中文", "字段", "实体", "表名", "说明"
            };
            var targetCols = cols.Where(c => hints.Any(h => c.IndexOf(h, StringComparison.OrdinalIgnoreCase) >= 0)).ToList();
            if (targetCols.Count == 0) targetCols = cols;
            if (targetCols.Count > 24) targetCols = targetCols.Take(24).ToList();

            var sb = new StringBuilder();
            sb.AppendLine($"-- D365 Metadata 跨字段模糊查：{table.DisplayName}");
            sb.AppendLine("-- 修改下方关键字后按 Ctrl+Enter 执行");
            sb.AppendLine("SELECT *");
            sb.AppendLine($"FROM {alias}");
            sb.AppendLine("WHERE");
            for (int i = 0; i < targetCols.Count; i++)
            {
                string prefix = i == 0 ? "    " : " OR ";
                string qc = SqlIdentifier.QuoteIfNeeded(targetCols[i]);
                sb.AppendLine($"{prefix}COALESCE(CAST({qc} AS VARCHAR), '') ILIKE '%{safeKeyword}%' ESCAPE '\\'");
            }
            sb.AppendLine("LIMIT 500;");
            return sb.ToString();
        }

        /// <summary>双表 LEFT JOIN 对账骨架。</summary>
        public static string LeftJoinSkeleton(AttachedTable tableA, AttachedTable tableB)
        {
            string a = SqlIdentifier.QuoteIfNeeded(tableA.Alias);
            string b = SqlIdentifier.QuoteIfNeeded(tableB.Alias);
            var keysA = NormalizeKeys(tableA, null);
            var keysB = FindMatchingKeys(tableB, keysA);
            string kA = SqlIdentifier.QuoteIfNeeded(keysA[0]);
            string kB = SqlIdentifier.QuoteIfNeeded(keysB[0]);

            return new StringBuilder()
                .AppendLine($"-- 双表 LEFT JOIN 骨架：{tableA.Alias} → {tableB.Alias}")
                .AppendLine("SELECT")
                .AppendLine("    a.*,")
                .AppendLine($"    CASE WHEN b.{kB} IS NULL THEN '未匹配' ELSE '已匹配' END AS match_status")
                .AppendLine($"FROM {a} a")
                .AppendLine($"LEFT JOIN {b} b ON a.{kA} = b.{kB}")
                .AppendLine("LIMIT 500;")
                .ToString();
        }

        /// <summary>生成单列空值与脏数据检查 SQL。</summary>
        public static string NullRateAudit(AttachedTable table)
        {
            string alias = SqlIdentifier.QuoteIfNeeded(table.Alias);
            if (table.Columns.Count == 0)
                return $"SELECT COUNT(*) AS row_count FROM {alias};";

            var sb = new StringBuilder();
            sb.AppendLine($"-- 全表空值率检查：{table.DisplayName}");
            for (int i = 0; i < table.Columns.Count; i++)
            {
                if (i > 0) sb.AppendLine("UNION ALL");
                string col = table.Columns[i].Name;
                string qc = SqlIdentifier.QuoteIfNeeded(col);
                string lit = SqlIdentifier.QuoteLiteral(col);
                sb.AppendLine(
                    $"SELECT {lit} AS column_name, COUNT(*) AS total_rows, " +
                    $"COUNT(*) FILTER (WHERE {qc} IS NULL OR TRIM(CAST({qc} AS VARCHAR)) = '') AS blank_rows, " +
                    $"COUNT(DISTINCT {qc}) AS distinct_values FROM {alias}");
            }
            sb.Append(';');
            return sb.ToString();
        }

        private static List<string> NormalizeKeys(AttachedTable table, IList<string> preferred)
        {
            if (preferred != null && preferred.Count > 0)
                return new List<string>(preferred);

            if (table.Columns.Count > 0)
            {
                // 优先挑选包含 id / code / key / no / 单号 / 编码 的首列
                string[] hints = { "id", "code", "key", "voucher", "order", "sku", "no", "编号", "编码", "单号", "主键" };
                foreach (var hint in hints)
                {
                    var hit = table.Columns.FirstOrDefault(c => c.Name.IndexOf(hint, StringComparison.OrdinalIgnoreCase) >= 0);
                    if (hit != null) return new List<string> { hit.Name };
                }
                return new List<string> { table.Columns[0].Name };
            }
            return new List<string> { "id" };
        }

        private static List<string> FindMatchingKeys(AttachedTable tableB, IList<string> keysA)
        {
            var result = new List<string>(keysA.Count);
            var missing = new List<string>();
            foreach (var ka in keysA)
            {
                var exact = tableB.Columns.FirstOrDefault(c => string.Equals(c.Name, ka, StringComparison.OrdinalIgnoreCase));
                if (exact != null) result.Add(exact.Name);
                else missing.Add(ka);
            }
            if (missing.Count > 0)
            {
                throw new InvalidOperationException(
                    $"表 {tableB.Alias} 中找不到与表 A 同名的连接键列：{string.Join("、", missing)}。" +
                    $"请确认两表键列名一致，或改用自定义 SQL 显式指定连接条件。");
            }
            return result;
        }

        private static string PickMeasureColumn(AttachedTable table)
        {
            string[] hints = { "amount", "amt", "qty", "quantity", "sum", "total", "price", "sales", "金额", "数量", "销量", "合计" };
            foreach (var hint in hints)
            {
                var hit = table.Columns.FirstOrDefault(c => c.Name.IndexOf(hint, StringComparison.OrdinalIgnoreCase) >= 0);
                if (hit != null) return hit.Name;
            }
            var numeric = table.Columns.FirstOrDefault(c =>
                c.DataType.IndexOf("INT", StringComparison.OrdinalIgnoreCase) >= 0 ||
                c.DataType.IndexOf("DOUBLE", StringComparison.OrdinalIgnoreCase) >= 0 ||
                c.DataType.IndexOf("DECIMAL", StringComparison.OrdinalIgnoreCase) >= 0 ||
                c.DataType.IndexOf("FLOAT", StringComparison.OrdinalIgnoreCase) >= 0);
            if (numeric != null) return numeric.Name;
            return table.Columns.Count > 1 ? table.Columns[1].Name : (table.Columns.Count == 1 ? table.Columns[0].Name : "amount");
        }

        private static string FindMatchingOrPickMeasure(AttachedTable tableB, string measureA)
        {
            var exact = tableB.Columns.FirstOrDefault(c => string.Equals(c.Name, measureA, StringComparison.OrdinalIgnoreCase));
            return exact != null ? exact.Name : PickMeasureColumn(tableB);
        }
    }
}

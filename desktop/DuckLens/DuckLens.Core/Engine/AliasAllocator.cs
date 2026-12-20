using System;
using System.Collections.Generic;
using System.IO;

namespace DuckLens.Core.Engine
{
    /// <summary>自动为挂接文件分配简洁安全的短表名（t1, t2, t3...）。</summary>
    public static class AliasAllocator
    {
        public static string AllocateNext(
            IEnumerable<string> existingAliases,
            string preferredAlias = null,
            IEnumerable<string> reservedAliases = null)
        {
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            if (existingAliases != null)
            {
                foreach (var a in existingAliases)
                {
                    if (!string.IsNullOrWhiteSpace(a)) used.Add(a.Trim());
                }
            }
            if (reservedAliases != null)
            {
                foreach (var a in reservedAliases)
                {
                    if (!string.IsNullOrWhiteSpace(a)) used.Add(a.Trim());
                }
            }

            if (!string.IsNullOrWhiteSpace(preferredAlias))
            {
                string trimmed = preferredAlias.Trim();
                if (SqlIdentifier.IsSafeAlias(trimmed) && !used.Contains(trimmed))
                    return trimmed;
            }

            int index = 1;
            while (true)
            {
                string candidate = "t" + index++;
                if (!used.Contains(candidate)) return candidate;
            }
        }

        public static string BuildDisplayName(string filePath, string sheetName)
        {
            string file = string.IsNullOrEmpty(filePath) ? "data" : Path.GetFileName(filePath);
            if (string.IsNullOrWhiteSpace(sheetName)) return file;
            return file + " [" + sheetName + "]";
        }
    }
}

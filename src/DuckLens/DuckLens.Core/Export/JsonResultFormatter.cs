using System.Collections.Generic;
using System.Text.Encodings.Web;
using System.Text.Json;

namespace DuckLens.Core.Export
{
    /// <summary>将查询结果格式化为 UTF-8 中文不转义的 JSON 数组。</summary>
    public static class JsonResultFormatter
    {
        private static readonly JsonSerializerOptions PrettyOptions = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
        };

        public static string Format(IList<string> headers, IEnumerable<string[]> rows)
        {
            var items = new List<Dictionary<string, string>>();
            if (headers != null && rows != null)
            {
                foreach (var row in rows)
                {
                    var obj = new Dictionary<string, string>(headers.Count);
                    for (int c = 0; c < headers.Count; c++)
                    {
                        string val = (row != null && c < row.Length) ? row[c] : null;
                        obj[headers[c]] = val;
                    }
                    items.Add(obj);
                }
            }

            return JsonSerializer.Serialize(items, PrettyOptions);
        }
    }
}

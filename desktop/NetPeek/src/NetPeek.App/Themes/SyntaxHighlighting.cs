using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Xml;
using ICSharpCode.AvalonEdit.Highlighting;
using ICSharpCode.AvalonEdit.Highlighting.Xshd;

namespace NetPeek.App.Themes;

/// <summary>
/// Provides token-driven C# and IL AvalonEdit syntax highlighting palettes
/// aligned with Cool Graphite Light and Dark theme dictionaries.
/// </summary>
public static class SyntaxHighlightingProvider
{
    private static readonly Dictionary<string, IHighlightingDefinition> CSharpCache = new(StringComparer.Ordinal);
    private static readonly Dictionary<string, IHighlightingDefinition> IlCache = new(StringComparer.Ordinal);

    public static IHighlightingDefinition GetCSharp(bool isDark)
    {
        var kw = ResolveColorHex("Color.Syntax.Keyword", isDark ? "#7CB7FF" : "#1D4ED8");
        var type = ResolveColorHex("Color.Syntax.Type", isDark ? "#5CC9B5" : "#0F766E");
        var str = ResolveColorHex("Color.Syntax.String", isDark ? "#E6A87C" : "#B45309");
        var comment = ResolveColorHex("Color.Syntax.Comment", isDark ? "#6E7B8B" : "#64748B");
        var num = ResolveColorHex("Color.Syntax.Number", isDark ? "#C4A8F8" : "#6D28D9");
        var pre = ResolveColorHex("Color.Syntax.Preprocessor", isDark ? "#9CA6B2" : "#4E5866");
        var key = $"{isDark}|{kw}|{type}|{str}|{comment}|{num}|{pre}";

        if (!CSharpCache.TryGetValue(key, out var def))
        {
            def = LoadXshd(BuildCSharpXshd(kw, type, str, comment, num, pre));
            CSharpCache[key] = def;
        }
        return def;
    }

    public static IHighlightingDefinition GetIL(bool isDark)
    {
        var directive = ResolveColorHex("Color.Syntax.Keyword", isDark ? "#7CB7FF" : "#1D4ED8");
        var opcode = ResolveColorHex("Color.Syntax.Type", isDark ? "#5CC9B5" : "#0F766E");
        var label = ResolveColorHex("Color.Syntax.Label", isDark ? "#D99B26" : "#B45309");
        var str = ResolveColorHex("Color.Syntax.String", isDark ? "#E6A87C" : "#B45309");
        var comment = ResolveColorHex("Color.Syntax.Comment", isDark ? "#6E7B8B" : "#64748B");
        var key = $"{isDark}|{directive}|{opcode}|{label}|{str}|{comment}";

        if (!IlCache.TryGetValue(key, out var def))
        {
            def = LoadXshd(BuildIlXshd(directive, opcode, label, str, comment));
            IlCache[key] = def;
        }
        return def;
    }

    private static string ResolveColorHex(string resourceKey, string fallback)
    {
        if (Application.Current?.TryFindResource(resourceKey) is Color c)
            return $"#{c.R:X2}{c.G:X2}{c.B:X2}";
        return fallback;
    }

    private static IHighlightingDefinition LoadXshd(string xshd)
    {
        using var sr = new StringReader(xshd);
        using var xr = XmlReader.Create(sr);
        return HighlightingLoader.Load(xr, HighlightingManager.Instance);
    }

    private static string BuildCSharpXshd(string kw, string type, string str, string comment, string num, string pre)
    {
        return $$"""
<?xml version="1.0"?>
<SyntaxDefinition name="NetPeekCSharp" xmlns="http://icsharpcode.net/sharpdevelop/syntaxdefinition/2008">
  <Color name="Comment" foreground="{{comment}}" />
  <Color name="String" foreground="{{str}}" />
  <Color name="Keyword" foreground="{{kw}}" fontWeight="bold" />
  <Color name="TypeKeyword" foreground="{{type}}" />
  <Color name="Number" foreground="{{num}}" />
  <Color name="Preprocessor" foreground="{{pre}}" />

  <RuleSet>
    <Span color="Comment" begin="//" />
    <Span color="Comment" multiline="true" begin="/\*" end="\*/" />
    <Span color="Preprocessor" begin="^\s*#" />
    <Span color="String">
      <Begin>"</Begin>
      <End>"</End>
      <RuleSet>
        <Span begin="\\" end="." />
      </RuleSet>
    </Span>
    <Span color="String">
      <Begin>'</Begin>
      <End>'</End>
      <RuleSet>
        <Span begin="\\" end="." />
      </RuleSet>
    </Span>

    <Keywords color="Keyword">
      <Word>abstract</Word><Word>as</Word><Word>async</Word><Word>await</Word><Word>base</Word>
      <Word>break</Word><Word>case</Word><Word>catch</Word><Word>checked</Word><Word>class</Word>
      <Word>const</Word><Word>continue</Word><Word>default</Word><Word>delegate</Word><Word>do</Word>
      <Word>else</Word><Word>enum</Word><Word>event</Word><Word>explicit</Word><Word>extern</Word>
      <Word>false</Word><Word>finally</Word><Word>fixed</Word><Word>for</Word><Word>foreach</Word>
      <Word>get</Word><Word>goto</Word><Word>if</Word><Word>implicit</Word><Word>in</Word>
      <Word>init</Word><Word>interface</Word><Word>internal</Word><Word>is</Word><Word>lock</Word>
      <Word>namespace</Word><Word>new</Word><Word>null</Word><Word>operator</Word><Word>out</Word>
      <Word>override</Word><Word>params</Word><Word>partial</Word><Word>private</Word><Word>protected</Word>
      <Word>public</Word><Word>readonly</Word><Word>record</Word><Word>ref</Word><Word>required</Word>
      <Word>return</Word><Word>sealed</Word><Word>set</Word><Word>sizeof</Word><Word>stackalloc</Word>
      <Word>static</Word><Word>struct</Word><Word>switch</Word><Word>this</Word><Word>throw</Word>
      <Word>true</Word><Word>try</Word><Word>typeof</Word><Word>unchecked</Word><Word>unsafe</Word>
      <Word>using</Word><Word>var</Word><Word>virtual</Word><Word>volatile</Word><Word>when</Word>
      <Word>where</Word><Word>while</Word><Word>yield</Word>
    </Keywords>

    <Keywords color="TypeKeyword">
      <Word>bool</Word><Word>byte</Word><Word>char</Word><Word>decimal</Word><Word>double</Word>
      <Word>dynamic</Word><Word>float</Word><Word>int</Word><Word>long</Word><Word>nint</Word>
      <Word>nuint</Word><Word>object</Word><Word>sbyte</Word><Word>short</Word><Word>string</Word>
      <Word>uint</Word><Word>ulong</Word><Word>ushort</Word><Word>void</Word>
    </Keywords>

    <Rule color="Number">\b0[xX][0-9a-fA-F_]+\b|\b\d+(\.\d+)?([eE][+-]?\d+)?[fFdDmMuUlL]*\b</Rule>
  </RuleSet>
</SyntaxDefinition>
""";
    }

    private static string BuildIlXshd(string directive, string opcode, string label, string str, string comment)
    {
        return $$"""
<?xml version="1.0"?>
<SyntaxDefinition name="NetPeekIL" xmlns="http://icsharpcode.net/sharpdevelop/syntaxdefinition/2008">
  <Color name="Comment" foreground="{{comment}}" />
  <Color name="String" foreground="{{str}}" />
  <Color name="Directive" foreground="{{directive}}" fontWeight="bold" />
  <Color name="Opcode" foreground="{{opcode}}" />
  <Color name="Label" foreground="{{label}}" />

  <RuleSet>
    <Span color="Comment" begin="//" />
    <Span color="Comment" multiline="true" begin="/\*" end="\*/" />
    <Span color="String" begin="&quot;" end="&quot;" />
    <Rule color="Label">\bIL_[0-9a-fA-F]{4}:?</Rule>
    <Rule color="Directive">\.[a-zA-Z_][a-zA-Z0-9_]*</Rule>
    <Keywords color="Opcode">
      <Word>nop</Word><Word>ret</Word><Word>call</Word><Word>callvirt</Word><Word>calli</Word>
      <Word>newobj</Word><Word>newarr</Word><Word>ldarg</Word><Word>ldarg.0</Word><Word>ldarg.1</Word>
      <Word>ldarg.2</Word><Word>ldarg.3</Word><Word>ldarg.s</Word><Word>ldloc</Word><Word>ldloc.0</Word>
      <Word>ldloc.1</Word><Word>ldloc.2</Word><Word>ldloc.3</Word><Word>ldloc.s</Word><Word>stloc</Word>
      <Word>stloc.0</Word><Word>stloc.1</Word><Word>stloc.2</Word><Word>stloc.3</Word><Word>stloc.s</Word>
      <Word>ldfld</Word><Word>stfld</Word><Word>ldsfld</Word><Word>stsfld</Word><Word>ldstr</Word>
      <Word>ldtoken</Word><Word>ldnull</Word><Word>ldc.i4</Word><Word>ldc.i4.0</Word><Word>ldc.i4.1</Word>
      <Word>ldc.i4.s</Word><Word>ldc.r4</Word><Word>ldc.r8</Word><Word>br</Word><Word>br.s</Word>
      <Word>brtrue</Word><Word>brtrue.s</Word><Word>brfalse</Word><Word>brfalse.s</Word>
      <Word>beq</Word><Word>bne.un</Word><Word>bgt</Word><Word>blt</Word><Word>bge</Word><Word>ble</Word>
      <Word>switch</Word><Word>leave</Word><Word>leave.s</Word><Word>endfinally</Word><Word>throw</Word>
      <Word>rethrow</Word><Word>box</Word><Word>unbox.any</Word><Word>castclass</Word><Word>isinst</Word>
      <Word>dup</Word><Word>pop</Word><Word>add</Word><Word>sub</Word><Word>mul</Word><Word>div</Word>
      <Word>ceq</Word><Word>cgt</Word><Word>clt</Word><Word>initobj</Word><Word>constrained.</Word>
    </Keywords>
  </RuleSet>
</SyntaxDefinition>
""";
    }
}

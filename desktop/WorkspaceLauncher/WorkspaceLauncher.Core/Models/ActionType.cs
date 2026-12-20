namespace WorkspaceLauncher.Core.Models
{
    /// <summary>
    /// 白名单动作枚举。ProcessLauncher 仅允许执行这里定义的动作类型，绝不执行任意命令字符串。
    /// </summary>
    public enum ActionType
    {
        TestUrl,
        ProdUrl,
        Folder,
        Tool,
        ObsidianNote,
        FileNote
    }
}

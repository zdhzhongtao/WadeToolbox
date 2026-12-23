export const SITE_NAME = 'KnowViz 知识可视化'
export const SITE_TAGLINE = '把课本里的知识点，变成可以动手操作的交互实验'

export const REPO_URL = 'https://github.com/zdhzhongtao/WadeToolbox'
export const SITE_LICENSE = 'MIT（代码）· 知识点内容为原创整理，仅供学习参考'

/** 无后端勘误入口：直接打开发布在 GitHub 仓库的 Issue 新建页，并预填标题与位置 */
export function errataUrl(topicTitle: string, route: string): string {
  const title = `[KnowViz 勘误] ${topicTitle}`
  const body = [
    `知识点：${topicTitle}`,
    `页面路由：${route}`,
    '',
    '问题描述：',
    '',
    '期望的修改：',
  ].join('\n')
  return `${REPO_URL}/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(body)}&labels=knowviz`
}

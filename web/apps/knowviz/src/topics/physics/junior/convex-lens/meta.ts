import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '凸透镜成像',
  summary: '在 PhET 几何光学仿真中拖动物体与透镜，观察不同物距下像的正倒、大小与虚实变化。',
  intro:
    '照相机、投影仪和放大镜里都有一块凸透镜，为什么它们成的像完全不同？拖动仿真中的蜡烛和透镜，改变物距 u 与焦距 f，观察屏幕上的像怎样变化。',
  subject: 'physics',
  stage: 'junior',
  slug: 'convex-lens',
  kind: 'embed',
  order: 1,
  embedId: 'geometric-optics',
  tags: ['光学', '凸透镜', '成像规律', '焦距', '实像与虚像'],
  aliases: ['凸透镜成像规律', '透镜成像', '放大镜', '照相机原理', '几何光学'],
  textbook: [
    { publisher: '人教版', volume: '八年级上册', chapter: '第五章 透镜及其应用' },
    { publisher: '苏科版', volume: '八年级上册', chapter: '第四章 光的折射 透镜' },
    { publisher: '北师大版', volume: '八年级下册', chapter: '第六章 常见的光学仪器' },
  ],
  prerequisites: ['光的折射', '透镜对光的作用'],
  related: [],
  predict: {
    prompt: '把物体放在凸透镜二倍焦距以外（u > 2f），所成的像是？',
    options: ['倒立、缩小的实像', '倒立、放大的实像', '正立、放大的虚像', '正立、缩小的虚像'],
    answer: 0,
    reveal:
      'u > 2f 时成倒立、缩小的实像，像距 v 满足 f < v < 2f，这就是照相机的成像原理。可以在仿真中把物距调大验证。',
  },
  inquiry: {
    conclusion:
      '凸透镜成像规律：u > 2f 时成倒立、缩小的实像（照相机）；f < u < 2f 时成倒立、放大的实像（投影仪）；u < f 时成正立、放大的虚像（放大镜）；u = 2f 时成倒立、等大的实像；u = f 时不成像。',
    hints: [
      '在仿真中勾选“虚像”显示选项，把物体移到焦点以内，观察虚像出现在物体同侧。',
      '保持焦距不变，逐渐增大物距：实像变小，像距也变小。',
      '尝试让物距等于焦距，观察折射光线是否平行射出、无法成像。',
    ],
  },
  pitfalls: [
    '物距 u 和像距 v 都是从透镜光心量起的距离；实像与物体在透镜两侧，虚像与物体在透镜同侧。',
    '“一倍焦距分虚实，二倍焦距分大小”：u = f 是实像与虚像的分界，u = 2f 是放大与缩小的分界。',
    '实像能用光屏承接，虚像不能用光屏承接，但人眼可以观察到虚像。',
  ],
  modelAssumptions:
    '本页通过 iframe 嵌入 PhET 官方“几何光学（Geometric Optics）”单文件 HTML5 仿真（中文界面），运行在浏览器本地，不加载外部脚本。仿真采用理想薄透镜模型，忽略透镜厚度与像差；页面中的读数与规律文字为 KnowViz 原创整理。黑盒仿真不支持页面内实时读数联动、URL 参数分享或 PNG 导出。',
  quiz: [
    {
      question: '凸透镜焦距 f = 10 cm，把蜡烛放在距透镜 15 cm 处，所成的像是（　）',
      options: ['倒立、缩小的实像', '倒立、放大的实像', '正立、放大的虚像', '正立、缩小的虚像'],
      answer: 1,
      explanation: 'f < u < 2f（10 cm < 15 cm < 20 cm），成倒立、放大的实像，像距 v > 2f，投影仪就是这个原理。',
    },
    {
      question: '用放大镜观察邮票时，邮票到放大镜的距离应满足（　）',
      options: ['u > 2f', 'u = 2f', 'f < u < 2f', 'u < f'],
      answer: 3,
      explanation: 'u < f 时成正立、放大的虚像，这就是放大镜的工作原理。',
    },
    {
      question: '关于凸透镜成像，下列说法正确的是（　）',
      options: ['实像都是倒立的，虚像都是正立的', '实像不能用光屏承接', '虚像都是缩小的', '物距越大，实像越大'],
      answer: 0,
      explanation:
        '凸透镜成的实像都是倒立的（可被光屏承接），虚像都是正立、放大的；成实像时物距增大，像距减小，像也变小。',
    },
  ],
  sources: [
    {
      label: 'PhET Interactive Simulations · Geometric Optics（University of Colorado Boulder）',
      url: 'https://phet.colorado.edu/zh_CN/simulations/geometric-optics',
      license: 'CC BY-NC 4.0',
    },
    { label: '人教版义务教育教科书·物理八年级上册 第五章 透镜及其应用' },
    { label: '本页文字讲解、小测与页面框架为 KnowViz 原创实现', license: 'MIT' },
  ],
}

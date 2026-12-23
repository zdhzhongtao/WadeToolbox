import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '一次函数中 k 与 b 的作用',
  summary: '拖动 k、b 两个滑块，观察直线 y = kx + b 的倾斜方向、倾斜程度与上下平移如何变化。',
  intro:
    '出租车计费、手机套餐、匀速行驶的路程……很多“匀速变化”的问题都可以写成 y = kx + b。直线的“陡不陡”和“从哪儿出发”分别由 k 和 b 决定，拖动滑块亲手把这两个开关拨一拨。',
  subject: 'math',
  stage: 'junior',
  slug: 'linear-function',
  kind: 'lab',
  order: 3,
  tags: ['函数', '一次函数', '直线', '斜率', '截距'],
  aliases: ['一次函数', '正比例函数', 'y=kx+b', '斜率', '截距'],
  textbook: [
    { publisher: '人教版', volume: '八年级下册', chapter: '第十九章 一次函数' },
    { publisher: '北师大版', volume: '八年级上册', chapter: '第四章 一次函数' },
    { publisher: '苏科版', volume: '八年级上册', chapter: '第六章 一次函数' },
  ],
  prerequisites: ['平面直角坐标系', '变量与函数'],
  related: ['math/junior/quadratic-function'],
  predict: {
    prompt: '一次函数 y = kx + b 中，改变 b 的取值（保持 k 不变），图像会发生什么变化？',
    options: ['绕原点旋转', '上下平移', '左右平移', '形状改变'],
    answer: 1,
    reveal:
      'k 不变说明倾斜方向和倾斜程度不变；b 是直线与 y 轴交点的纵坐标，所以改变 b 只会让直线上下平移，并且始终经过点 (0, b)。',
  },
  inquiry: {
    conclusion:
      '一次函数 y = kx + b（k ≠ 0）的图像是一条直线：k 决定直线的倾斜方向和倾斜程度（k > 0 时 y 随 x 增大而增大，k < 0 时 y 随 x 增大而减小，|k| 越大直线越陡）；b 决定直线与 y 轴交点的位置，改变 b 只是上下平移。',
    hints: [
      '固定 k，只拖动 b：直线形状不变，整体上下平移。',
      '固定 b，只拖动 k：直线始终经过 (0, b)，但越来越陡或越来越平。',
      '当 b = 0 时，y = kx 是正比例函数，直线经过原点。',
    ],
  },
  pitfalls: [
    '一次函数要求 k ≠ 0；k = 0 时 y = b 是常函数，图像是一条水平线，不是一次函数。',
    '直线与 x 轴的交点横坐标是 −b/k，与 y 轴的交点纵坐标是 b，不要混淆。',
    '“k 越大直线越陡”只在同号情况下比较 |k|；k = −3 的直线比 k = 1 的更陡。',
  ],
  modelAssumptions:
    '坐标系每格代表 1 个单位，视窗范围为 x ∈ [−6, 6]、y ∈ [−6, 6]。k 的范围为 −4～4（步长 0.25 且不为 0），b 的范围为 −6～6（步长 0.5）。超出范围的参数会被夹紧，读数保留两位小数。',
  quiz: [
    {
      question: '一次函数 y = −2x + 3 的图像经过（　）',
      options: ['第一、二、三象限', '第一、二、四象限', '第一、三、四象限', '第二、三、四象限'],
      answer: 1,
      explanation: 'k = −2 < 0 直线下降，b = 3 > 0 与 y 轴交于正半轴，图像经过第一、二、四象限。',
    },
    {
      question: '若一次函数 y = kx + b 的图像经过第一、三、四象限，则（　）',
      options: ['k > 0，b > 0', 'k > 0，b < 0', 'k < 0，b > 0', 'k < 0，b < 0'],
      answer: 1,
      explanation: '经过第一、三象限说明 k > 0（上升），再经过第四象限说明与 y 轴交于负半轴，即 b < 0。',
    },
    {
      question: '直线 y = 2x + 4 与 x 轴的交点坐标是（　）',
      options: ['(0, 4)', '(−2, 0)', '(2, 0)', '(0, −2)'],
      answer: 1,
      explanation: '令 y = 0，得 2x + 4 = 0，x = −2，所以交点为 (−2, 0)。',
    },
  ],
  sources: [
    { label: '人教版义务教育教科书·数学八年级下册 第十九章 一次函数' },
    { label: 'Mafs 数学可视化库（MIT License）', url: 'https://mafs.dev', license: 'MIT' },
    { label: '本页交互模型、图形与文字为 KnowViz 原创实现', license: 'MIT' },
  ],
}

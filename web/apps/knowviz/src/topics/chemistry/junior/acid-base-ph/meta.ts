import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '酸碱 pH 与指示剂',
  summary: '在 PhET 酸碱溶液中观察不同浓度溶液的 pH、离子与指示剂颜色，理解酸碱性、中和与稀释。',
  intro:
    '柠檬汁是酸的、肥皂水是碱的、纯水是中性的。为什么有的溶液让紫色石蕊变红，有的变蓝？溶液里到底多了什么粒子？打开仿真，用 pH 计和指示剂测一测。',
  subject: 'chemistry',
  stage: 'junior',
  slug: 'acid-base-ph',
  kind: 'embed',
  order: 1,
  embedId: 'acid-base-solutions',
  tags: ['化学', '酸碱', 'pH', '指示剂', '中和反应', '离子'],
  aliases: ['pH值', '酸碱指示剂', '石蕊', '酚酞', '酸碱性'],
  textbook: [
    { publisher: '人教版', volume: '九年级下册', chapter: '第十单元 酸和碱' },
    { publisher: '沪教版', volume: '九年级下册', chapter: '第五章 初识酸和碱' },
    { publisher: '鲁教版', volume: '九年级全一册', chapter: '第七单元 常见的酸和碱' },
  ],
  prerequisites: ['常见酸和碱的性质', '溶液的组成'],
  related: [],
  predict: {
    prompt: '向滴有酚酞试液的氢氧化钠溶液中逐滴加入稀盐酸，溶液颜色会怎样变化？',
    options: ['由红色变为无色', '由无色变为红色', '始终为红色', '始终为无色'],
    answer: 0,
    reveal:
      '氢氧化钠溶液显碱性，使酚酞变红；加入稀盐酸发生中和反应生成氯化钠和水，溶液变为中性或酸性时酚酞变为无色（恰好完全反应时由红色恰好变为无色）。',
  },
  inquiry: {
    conclusion:
      '溶液的酸碱度常用 pH 表示：pH < 7 呈酸性，pH = 7 呈中性，pH > 7 呈碱性。酸性溶液能使紫色石蕊变红、不能使酚酞变色；碱性溶液能使紫色石蕊变蓝、使无色酚酞变红。酸和碱发生中和反应生成盐和水。',
    hints: [
      '在仿真中切换强酸与弱酸，比较相同浓度下的 pH 和导电性（离子浓度）。',
      '向烧杯中加水稀释酸溶液，观察 pH 向 7 靠近但不会超过 7。',
      '打开 pH 计和指示剂，对比红色石蕊、蓝色石蕊和酚酞在不同溶液中的颜色。',
    ],
  },
  pitfalls: [
    'pH 越小酸性越强，pH 越大碱性越强；不能把 pH 大理解为“酸性强”。',
    '用湿润的 pH 试纸测溶液 pH 会稀释待测液，导致结果不准确。',
    '中和反应一定生成盐和水，但生成盐和水的反应不一定是中和反应（如 CO₂ 与 NaOH 反应）。',
    '指示剂只能指示酸碱性，不能测定 pH 的具体数值。',
  ],
  modelAssumptions:
    '本页通过 iframe 嵌入 PhET 官方“酸碱溶液（Acid-Base Solutions）”单文件 HTML5 仿真（中文界面），运行在浏览器本地，不加载外部脚本。仿真以理想稀溶液模型展示水的电离平衡、酸的电离程度与 pH，忽略活度系数与温度对水的离子积的影响（按 25 ℃ 处理）；黑盒仿真不支持页面内实时读数联动、URL 参数分享或 PNG 导出。',
  quiz: [
    {
      question: '某溶液的 pH = 3，则该溶液显（　）',
      options: ['酸性', '中性', '碱性', '无法判断'],
      answer: 0,
      explanation: 'pH < 7 的溶液呈酸性，pH 越小酸性越强。',
    },
    {
      question: '能使无色酚酞试液变红的溶液，一定能使紫色石蕊试液（　）',
      options: ['变红', '变蓝', '不变色', '先变红后变蓝'],
      answer: 1,
      explanation: '使无色酚酞变红说明溶液呈碱性，碱性溶液能使紫色石蕊试液变蓝。',
    },
    {
      question: '关于中和反应，下列说法正确的是（　）',
      options: ['酸和碱反应生成盐和水的反应', '生成盐和水的反应一定是中和反应', '中和反应一定放热但溶液 pH 不变', '只有强酸强碱才能发生中和反应'],
      answer: 0,
      explanation: '中和反应是酸与碱作用生成盐和水的反应；生成盐和水的反应不一定是中和反应，如酸性氧化物与碱的反应。',
    },
  ],
  sources: [
    {
      label: 'PhET Interactive Simulations · Acid-Base Solutions（University of Colorado Boulder）',
      url: 'https://phet.colorado.edu/zh_CN/simulations/acid-base-solutions',
      license: 'CC BY-NC 4.0',
    },
    { label: '人教版义务教育教科书·化学九年级下册 第十单元 酸和碱' },
    { label: '本页文字讲解、小测与页面框架为 KnowViz 原创实现', license: 'MIT' },
  ],
}

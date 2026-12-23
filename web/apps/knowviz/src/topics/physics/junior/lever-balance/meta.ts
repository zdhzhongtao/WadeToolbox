import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '杠杆平衡',
  summary: '在 PhET 平衡游戏中摆放重物、拖动支点，探索杠杆平衡条件：动力×动力臂 = 阻力×阻力臂。',
  intro:
    '用撬棍撬起大石头、用天平称量物体、用跷跷板玩闹——它们都遵循同一个古老的规律。在仿真中把不同重量的物体放到杠杆不同位置，猜一猜怎样才能让它保持水平平衡？',
  subject: 'physics',
  stage: 'junior',
  slug: 'lever-balance',
  kind: 'embed',
  order: 3,
  embedId: 'balancing-act',
  tags: ['力学', '杠杆', '杠杆平衡条件', '力臂', '简单机械'],
  aliases: ['杠杆原理', '杠杆平衡条件', '力矩', '动力臂阻力臂'],
  textbook: [
    { publisher: '人教版', volume: '八年级下册', chapter: '第十二章 简单机械 第 1 节 杠杆' },
    { publisher: '苏科版', volume: '九年级上册', chapter: '第十一章 简单机械和功' },
    { publisher: '北师大版', volume: '八年级下册', chapter: '第九章 机械和功' },
  ],
  prerequisites: ['力的三要素', '重力'],
  related: [],
  predict: {
    prompt: '左侧距离支点 2 格处放一个重 10 N 的物体，为了让杠杆平衡，右侧距离支点 4 格处应放多重的物体？',
    options: ['5 N', '10 N', '20 N', '40 N'],
    answer: 0,
    reveal:
      '根据 F₁L₁ = F₂L₂：10 N × 2 = F₂ × 4，得 F₂ = 5 N。离支点越远越省力。',
  },
  inquiry: {
    conclusion:
      '杠杆平衡条件：动力 × 动力臂 = 阻力 × 阻力臂，即 F₁L₁ = F₂L₂。力臂是从支点到力的作用线的垂直距离；当动力臂大于阻力臂时省力（省力杠杆），反之费力（费力杠杆），动力臂等于阻力臂时既不省力也不费力（等臂杠杆）。',
    hints: [
      '在同一位置放不同数量的重物，观察“力×力臂”的乘积才决定平衡。',
      '在仿真中拖动支点到杠杆正中央，左右放相同重物且距离相等时杠杆平衡（等臂杠杆）。',
      '试着让多个物体放在同一侧不同位置，看看它们的“力矩和”如何与另一侧平衡。',
    ],
  },
  pitfalls: [
    '力臂是支点到力的作用线的垂直距离，不是支点到力的作用点的距离（力的方向与杠杆不垂直时尤其要注意）。',
    '杠杆平衡看的是力与力臂的乘积，不是只看力的大小。',
    '省力的杠杆一定费距离，既不省功。“省力”不等于“省功”。',
  ],
  modelAssumptions:
    '本页通过 iframe 嵌入 PhET 官方“平衡游戏（Balancing Act）”单文件 HTML5 仿真（中文界面），运行在浏览器本地，不加载外部脚本。仿真采用理想杠杆模型，忽略杠杆自重、支点摩擦与物体形变；重物的重量以 N 为单位显示。黑盒仿真不支持页面内实时读数联动、URL 参数分享或 PNG 导出。',
  quiz: [
    {
      question: '杠杆平衡时，动力为 30 N，动力臂为 0.4 m，阻力臂为 0.2 m，则阻力为（　）',
      options: ['15 N', '30 N', '60 N', '120 N'],
      answer: 2,
      explanation: '由 F₁L₁ = F₂L₂ 得 F₂ = (30 × 0.4) / 0.2 = 60 N。',
    },
    {
      question: '使用镊子夹取物品时，镊子属于（　）',
      options: ['省力杠杆', '费力杠杆', '等臂杠杆', '不属于杠杆'],
      answer: 1,
      explanation: '使用镊子时动力臂小于阻力臂，是费力杠杆，但能省距离、便于精细操作。',
    },
    {
      question: '关于杠杆力臂，下列说法正确的是（　）',
      options: ['力臂是支点到力的作用点的距离', '力臂是支点到力的作用线的垂直距离', '力臂就是杠杆的长度', '力臂一定在杠杆上'],
      answer: 1,
      explanation: '力臂是支点到力的作用线的垂直距离；当力的方向与杠杆垂直时，它才在杠杆上。',
    },
  ],
  sources: [
    {
      label: 'PhET Interactive Simulations · Balancing Act（University of Colorado Boulder）',
      url: 'https://phet.colorado.edu/zh_CN/simulations/balancing-act',
      license: 'CC BY-NC 4.0',
    },
    { label: '人教版义务教育教科书·物理八年级下册 第十二章 简单机械' },
    { label: '本页文字讲解、小测与页面框架为 KnowViz 原创实现', license: 'MIT' },
  ],
}

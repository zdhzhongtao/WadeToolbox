import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '二次函数图像与系数',
  summary: '用滑块改变 a、b、c，实时观察抛物线开口、对称轴、顶点和与 x 轴交点如何变化。',
  intro:
    '篮球出手后的飞行轨迹、喷泉的水柱、大桥的拱形，都可以用二次函数来描述。抛物线能张多宽、开口朝哪边、最高点在哪里，其实都由 y = ax² + bx + c 里的三个系数 a、b、c 决定。',
  subject: 'math',
  stage: 'junior',
  slug: 'quadratic-function',
  kind: 'lab',
  order: 2,
  tags: ['函数', '抛物线', '顶点', '对称轴', '判别式'],
  aliases: ['抛物线', '一元二次方程图像', '顶点式', '二次函数'],
  textbook: [
    { publisher: '人教版', volume: '九年级上册', chapter: '第二十二章 二次函数' },
    { publisher: '北师大版', volume: '九年级下册', chapter: '第二章 二次函数' },
    { publisher: '浙教版', volume: '九年级上册', chapter: '第一章 二次函数' },
  ],
  prerequisites: ['一次函数的图像', '配方法与一元二次方程'],
  related: [],
  predict: {
    prompt: '当 a < 0 时，抛物线 y = ax² + bx + c 的开口方向和最值分别是什么？',
    options: ['开口向上，有最小值', '开口向下，有最大值', '开口向下，有最小值', '开口方向与 b 有关'],
    answer: 1,
    reveal: 'a 决定开口方向：a < 0 时开口向下，顶点是最高点，所以函数有最大值。',
  },
  inquiry: {
    conclusion:
      '二次函数 y = ax² + bx + c（a ≠ 0）的图像是一条抛物线：a 决定开口方向与宽窄，对称轴为 x = −b/(2a)，顶点坐标为 (−b/(2a), (4ac − b²)/(4a))，判别式 Δ = b² − 4ac 决定与 x 轴的交点个数。',
    hints: [
      '|a| 越大，抛物线开口越窄；|a| 越小，开口越宽。',
      '保持 a、c 不变，改变 b：对称轴左右移动，但图像始终经过 y 轴上的点 (0, c)。',
      'Δ > 0 两个交点，Δ = 0 一个交点，Δ < 0 没有交点。',
    ],
  },
  pitfalls: [
    'a 不能等于 0，否则就不是二次函数了。',
    '对称轴是直线 x = −b/(2a)，不是 (2a, b) 这样的点。',
    'b 的符号不能单独决定对称轴位置，要看 −b/(2a) 的整体符号。',
  ],
  modelAssumptions:
    '网格每格代表 1 个单位，视窗范围为 x ∈ [−6, 6]、y ∈ [−6, 8]。参数按步长取整（a 每步 0.25 且不为 0，b、c 每步 0.5），超出范围的输入会被夹紧。数值面板保留两位小数，仅用于教学观察，不代表精确实数。',
  quiz: [
    {
      question: '抛物线 y = 2x² − 4x + 1 的对称轴是（　）',
      options: ['x = −1', 'x = 1', 'x = 2', 'x = −2'],
      answer: 1,
      explanation: '对称轴 x = −b/(2a) = −(−4)/(2×2) = 1。',
    },
    {
      question: '若二次函数图像开口向下，且顶点在 x 轴上方，则它与 x 轴的交点个数是（　）',
      options: ['0 个', '1 个', '2 个', '无法确定'],
      answer: 2,
      explanation: '开口向下且最高点在 x 轴上方，抛物线必与 x 轴有两个交点，此时 Δ > 0。',
    },
    {
      question: '把 y = x² 的图像向左平移 2 个单位，再向上平移 3 个单位，得到的解析式是（　）',
      options: ['y = (x − 2)² + 3', 'y = (x + 2)² + 3', 'y = (x + 2)² − 3', 'y = (x − 2)² − 3'],
      answer: 1,
      explanation: '“左加右减、上加下减”：向左 2 得 (x + 2)²，再向上 3 得 +3。',
    },
  ],
  sources: [
    { label: '人教版义务教育教科书·数学九年级上册 第二十二章 二次函数' },
    { label: 'Mafs 数学可视化库（MIT License）', url: 'https://mafs.dev', license: 'MIT' },
    { label: '本页交互模型、图形与文字为 KnowViz 原创实现', license: 'MIT' },
  ],
}

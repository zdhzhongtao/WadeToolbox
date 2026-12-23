import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '三角函数与单位圆',
  summary: '拖动单位圆上的角度，观察 sin、cos、tan 的坐标意义、符号规律与特殊角精确值。',
  intro:
    '摩天轮座舱的高度、正弦交流电的电压、声波的振动……所有周期性变化都可以用单位圆上的旋转来描述。把角度放回半径为 1 的圆上，正弦、余弦、正切就不再只是公式，而是看得见的坐标。',
  subject: 'math',
  stage: 'senior',
  slug: 'unit-circle',
  kind: 'lab',
  order: 4,
  tags: ['三角函数', '单位圆', '弧度', '特殊角', '周期'],
  aliases: ['任意角的三角函数', '正弦', '余弦', '正切', '弧度制'],
  textbook: [
    { publisher: '人教A版', volume: '必修第一册', chapter: '第五章 三角函数 5.2 任意角的三角函数' },
    { publisher: '北师大版', volume: '必修第二册', chapter: '第一章 三角函数' },
    { publisher: '苏教版', volume: '必修第一册', chapter: '第七章 三角函数' },
  ],
  prerequisites: ['锐角三角函数', '平面直角坐标系'],
  related: ['math/junior/linear-function'],
  predict: {
    prompt: '在单位圆中，终边落在第二象限的角，它的 sin 值与 cos 值的符号是？',
    options: ['sin > 0，cos > 0', 'sin > 0，cos < 0', 'sin < 0，cos > 0', 'sin < 0，cos < 0'],
    answer: 1,
    reveal:
      '终边在第二象限时点的横坐标 x < 0、纵坐标 y > 0，而 cos = x、sin = y，所以 sin > 0、cos < 0（“一全正，二正弦，三正切，四余弦”）。',
  },
  inquiry: {
    conclusion:
      '在单位圆中，设角 α 的终边与单位圆交于点 P(x, y)，则 cos α = x，sin α = y，tan α = y/x（x ≠ 0）。因此 sin、cos 的取值范围都是 [−1, 1]，sin²α + cos²α = 1；符号按象限为“一全正、二正弦、三正切、四余弦”。',
    hints: [
      '拖动角度到 90° 附近，观察 tan 的数值急剧增大到不存在（绝对值趋向无穷）。',
      '旋转一周（0° → 360°）时，sin 和 cos 的数值重复相同的周期变化。',
      '切到 30°、45°、60° 预设，对照表格里的 √ 形式精确值。',
    ],
  },
  pitfalls: [
    'tan α 在 α = 90°、270° 等位置不存在（分母 x = 0），不是 0 也不是无穷大。',
    '弧度制下 180° = π rad，但 π 是无理数，不能写成 180° = 3.14 rad 来精确计算。',
    '单位圆上 cos 对应横坐标 x、sin 对应纵坐标 y，不要记反。',
    'sin²α 表示 (sin α)²，与 sin(α²) 不同。',
  ],
  modelAssumptions:
    '角度以 5° 为步长在 0°～360° 之间取整，弧度显示使用有理数倍 π 的近似（仅在 5° 的整数倍时可写成简单分数）。数值读数保留三位小数；当角度为 90°、270° 等使分母为 0 的位置时 tan 显示“不存在”。本模型只展示单位圆定义，不涉及诱导公式的完整推导。',
  quiz: [
    {
      question: '已知角 α 的终边经过点 P(−3, 4)，则 sin α =（　）',
      options: ['−3/5', '4/5', '−4/5', '3/5'],
      answer: 1,
      explanation: 'r = √((−3)² + 4²) = 5，sin α = y/r = 4/5，cos α = x/r = −3/5。',
    },
    {
      question: '下列各式中，值为负数的是（　）',
      options: ['sin 120°', 'cos 120°', 'tan 60°', 'sin 60°'],
      answer: 1,
      explanation: '120° 在第二象限，横坐标为负，所以 cos 120° = −1/2 < 0；sin 120° = √3/2、tan 60° = √3、sin 60° = √3/2 都为正。',
    },
    {
      question: '计算 sin²30° + cos²30° 的值为（　）',
      options: ['0', '1/2', '1', '2'],
      answer: 2,
      explanation: '由同角三角函数基本关系 sin²α + cos²α = 1，对任意角 α 都成立，所以结果为 1。',
    },
  ],
  sources: [
    { label: '人教A版普通高中教科书·数学必修第一册 第五章 三角函数' },
    { label: 'Mafs 数学可视化库（MIT License）', url: 'https://mafs.dev', license: 'MIT' },
    { label: '本页交互模型、图形与文字为 KnowViz 原创实现', license: 'MIT' },
  ],
}

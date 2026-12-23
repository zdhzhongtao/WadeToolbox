import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '化学方程式配平',
  summary: '在 PhET 配平化学方程式中调整化学计量数，让反应前后每种原子的数目相等，理解质量守恒定律。',
  intro:
    '把铁钉放进硫酸铜溶液，铁钉表面会析出红色的铜；把木炭点燃，会生成二氧化碳。化学反应前后原子的种类和数目都不变，那为什么化学方程式有时看起来“不平衡”？动手配平，找出使原子守恒的计量数。',
  subject: 'chemistry',
  stage: 'junior',
  slug: 'balancing-equations',
  kind: 'embed',
  order: 2,
  embedId: 'balancing-chemical-equations',
  tags: ['化学', '化学方程式', '配平', '质量守恒定律', '化学计量数'],
  aliases: ['化学方程式', '配平', '质量守恒', '方程式配平'],
  textbook: [
    { publisher: '人教版', volume: '九年级上册', chapter: '第五单元 化学方程式' },
    { publisher: '沪教版', volume: '九年级上册', chapter: '第四章 化学方程式' },
    { publisher: '鲁教版', volume: '九年级全一册', chapter: '第五单元 定量研究化学反应' },
  ],
  prerequisites: ['元素符号与化学式', '化学反应的现象与本质'],
  related: [],
  predict: {
    prompt: '配平化学方程式 CH₄ + O₂ → CO₂ + H₂O 时，O₂ 前面的化学计量数应该是（　）',
    options: ['1', '2', '3', '4'],
    answer: 1,
    reveal:
      '先配 H：左边 4 个 H，右边 H₂O 前配 2；再配 C：CO₂ 前配 1；最后配 O：右边共 2 + 2×1 = 4 个 O，所以 O₂ 前配 2。配平后为 CH₄ + 2O₂ → CO₂ + 2H₂O。',
  },
  inquiry: {
    conclusion:
      '质量守恒定律：参加化学反应的各物质的质量总和等于反应后生成的各物质的质量总和。配平化学方程式就是在化学式前面配上适当的化学计量数，使反应前后每种元素的原子数目都相等；配平只能改变化学式前面的计量数，不能改变化学式右下角的数字。',
    hints: [
      '先配平原子种类少或只在一种物质中出现的元素，例如先把 C 或 H 配平，再配 O。',
      '用“最小公倍数法”：找出两边出现次数相差较大的原子，求其个数的最小公倍数。',
      '配平完成后，逐个检查每种原子的数目，并注意化学计量数要化成最简整数比。',
    ],
  },
  pitfalls: [
    '配平时只能改变化学式前面的化学计量数，绝不能改动化学式右下角的角标（如把 H₂O 改成 H₂O₂）。',
    '化学计量数为 1 时通常省略不写，不要写成 1O₂。',
    '配平后要检查两边各原子的种类和数目是否相等，不要漏配或只配一种元素。',
    '化学方程式中出现气体或沉淀时，需在相应化学式右边标注 ↑ 或 ↓（反应物中已有气体则不再标）。',
  ],
  modelAssumptions:
    '本页通过 iframe 嵌入 PhET 官方“配平化学方程式（Balancing Chemical Equations）”单文件 HTML5 仿真（中文界面），运行在浏览器本地，不加载外部脚本。仿真用球棍模型表示分子与原子，只演示反应物与生成物的原子守恒，不涉及反应条件、反应速率、能量变化与副反应；黑盒仿真不支持页面内实时读数联动、URL 参数分享或 PNG 导出。',
  quiz: [
    {
      question: '配平化学方程式 __Fe + __O₂ → __Fe₃O₄，三个化学计量数依次是（　）',
      options: ['3、2、1', '1、1、1', '3、4、1', '2、3、1'],
      answer: 0,
      explanation: '右边 Fe₃O₄ 含 3 个 Fe、4 个 O，所以左边 Fe 前配 3，O₂ 前配 2（提供 4 个 O），得到 3Fe + 2O₂ → Fe₃O₄。',
    },
    {
      question: '根据质量守恒定律，下列说法正确的是（　）',
      options: ['10 g 冰融化成 10 g 水符合质量守恒定律', '镁条燃烧后固体质量增加，说明不遵守质量守恒定律', '化学反应前后原子的种类和数目都不变', '化学反应前后分子的种类和数目都不变'],
      answer: 2,
      explanation:
        '质量守恒定律适用于化学变化，冰融化是物理变化；镁燃烧是镁与氧气化合生成氧化镁，参加反应的镁和氧气质量之和等于生成的氧化镁质量，固体质量增加是因为结合了氧气；化学反应前后原子种类、数目不变，分子种类一定改变。',
    },
    {
      question: '配平 __C₂H₂ + __O₂ → __CO₂ + __H₂O，H₂O 前面的化学计量数是（　）',
      options: ['1', '2', '3', '4'],
      answer: 1,
      explanation:
        '先配 C：左边 2 个 C（每分子 C₂H₂），右边 CO₂ 前配 2；再配 H：左边 2 个 H，H₂O 前配 1；配平后 O 右边共 2×2 + 1 = 5 个 O，O₂ 前配 5/2，整体乘 2 得最简整数比：2C₂H₂ + 5O₂ → 4CO₂ + 2H₂O，所以 H₂O 前化学计量数为 2。',
    },
  ],
  sources: [
    {
      label: 'PhET Interactive Simulations · Balancing Chemical Equations（University of Colorado Boulder）',
      url: 'https://phet.colorado.edu/zh_CN/simulations/balancing-chemical-equations',
      license: 'CC BY-NC 4.0',
    },
    { label: '人教版义务教育教科书·化学九年级上册 第五单元 化学方程式' },
    { label: '本页文字讲解、小测与页面框架为 KnowViz 原创实现', license: 'MIT' },
  ],
}

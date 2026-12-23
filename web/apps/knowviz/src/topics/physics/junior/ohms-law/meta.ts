import type { TopicMeta } from '../../../../core/types'

export const meta: TopicMeta = {
  title: '欧姆定律与串并联电路',
  summary: '在 PhET 直流电路套件中搭建串联、并联电路，拖动变阻器测量电流与电压，验证欧姆定律。',
  intro:
    '家里一盏灯坏了，其他灯还能亮；但一串节日彩灯里坏了一颗，整串都不亮——串联和并联的区别就藏在这里。用仿真搭建电路，测一测电流、电压和电阻之间到底遵循什么关系。',
  subject: 'physics',
  stage: 'junior',
  slug: 'ohms-law',
  kind: 'embed',
  order: 2,
  embedId: 'circuit-construction-kit-dc',
  tags: ['电学', '欧姆定律', '串联电路', '并联电路', '电阻'],
  aliases: ['欧姆定律', '串联与并联', '电路', '电流电压电阻', 'IU=IR'],
  textbook: [
    { publisher: '人教版', volume: '九年级全一册', chapter: '第十七章 欧姆定律' },
    { publisher: '北师大版', volume: '九年级全一册', chapter: '第十二章 欧姆定律' },
    { publisher: '苏科版', volume: '九年级上册', chapter: '第十四章 欧姆定律' },
  ],
  prerequisites: ['电流与电路', '电压与电阻'],
  related: [],
  predict: {
    prompt: '两个阻值不同的电阻并联接入电路，则（　）',
    options: ['总电阻大于任一分电阻', '总电阻小于任一分电阻', '总电阻等于两个电阻之和', '无法判断'],
    answer: 1,
    reveal:
      '并联相当于增大了导体的横截面积，总电阻比任何一个分电阻都小（1/R = 1/R₁ + 1/R₂）；各支路两端电压相等，干路电流等于各支路电流之和。',
  },
  inquiry: {
    conclusion:
      '欧姆定律：导体中的电流与导体两端的电压成正比，与导体的电阻成反比，I = U/R。串联电路电流处处相等、总电压等于各部分电压之和、总电阻等于各电阻之和；并联电路各支路电压相等、干路电流等于各支路电流之和、总电阻的倒数等于各电阻倒数之和。',
    hints: [
      '在仿真中先画一个串联电路，串联两个电阻，用电压表和电流表测量每一段。',
      '再改成并联电路，比较干路电流与各支路电流之和。',
      '拖动变阻器改变电阻，观察电流表读数，验证 I 与 R 成反比。',
    ],
  },
  pitfalls: [
    '公式 I = U/R 中 U 是导体两端的电压、R 是导体的电阻，三者必须对应同一段导体或同一个电路。',
    '串联电路中电流处处相等，不能直接套用“电压相等”；并联电路中电压相等，不能直接套用“电流相等”。',
    '并联总电阻一定比最小的分电阻还小，不要误以为“电阻越并越大”。',
    '连接电流表时要串联、电压表要并联，且注意正负接线柱。',
  ],
  modelAssumptions:
    '本页通过 iframe 嵌入 PhET 官方“电路搭建套件：直流（Circuit Construction Kit: DC）”单文件 HTML5 仿真（中文界面），运行在浏览器本地，不加载外部脚本。仿真采用理想导线与理想电表模型，忽略导线电阻、电表内阻与温度对电阻的影响；化学电池内阻忽略不计。黑盒仿真不支持页面内实时读数联动、URL 参数分享或 PNG 导出。',
  quiz: [
    {
      question: '一个阻值为 20 Ω 的定值电阻两端电压为 6 V，通过它的电流是（　）',
      options: ['0.3 A', '3 A', '120 A', '0.03 A'],
      answer: 0,
      explanation: '由欧姆定律 I = U/R = 6 V / 20 Ω = 0.3 A。',
    },
    {
      question: '两个阻值均为 10 Ω 的电阻并联，总电阻为（　）',
      options: ['20 Ω', '10 Ω', '5 Ω', '0 Ω'],
      answer: 2,
      explanation: '并联总电阻 1/R = 1/10 + 1/10 = 1/5，所以 R = 5 Ω，相当于横截面积加倍。',
    },
    {
      question: '在串联电路中，下列说法正确的是（　）',
      options: ['各电阻两端电压一定相等', '各电阻中电流一定相等', '总电阻小于任一电阻', '总电流等于各电阻电流之和'],
      answer: 1,
      explanation: '串联电路只有一条电流路径，电流处处相等；总电压等于各部分电压之和，总电阻等于各电阻之和。',
    },
  ],
  sources: [
    {
      label: 'PhET Interactive Simulations · Circuit Construction Kit: DC（University of Colorado Boulder）',
      url: 'https://phet.colorado.edu/zh_CN/simulations/circuit-construction-kit-dc',
      license: 'CC BY-NC 4.0',
    },
    { label: '人教版义务教育教科书·物理九年级全一册 第十七章 欧姆定律' },
    { label: '本页文字讲解、小测与页面框架为 KnowViz 原创实现', license: 'MIT' },
  ],
}

import type { TopicMeta } from '../../../core/types'

export const meta: TopicMeta = {
  title: '勾股定理（模板）',
  summary: '模板：探索画板 / 参数实验室类型知识点的最小可复制结构说明。',
  intro: '复制本目录到 src/topics/<subject>/<stage>/<slug>/ 后修改此文件即可新增一个知识点。',
  subject: 'math',
  stage: 'junior',
  slug: '_template-canvas',
  kind: 'canvas',
  order: 99,
  tags: ['模板'],
  aliases: ['模板知识点'],
  textbook: [{ publisher: '模板出版社', volume: '示例册', chapter: '示例章节' }],
  prerequisites: [],
  related: [],
  predict: {
    prompt: '模板预览：拖动滑块后图像会怎样变化？',
    options: ['变大', '变小'],
    answer: 0,
    reveal: '这里填写答案揭晓后的解释。',
  },
  inquiry: {
    conclusion: '这里填写探究结论。',
    hints: ['这里填写观察提示。'],
  },
  pitfalls: ['这里填写易错点。'],
  modelAssumptions: '这里填写模型简化说明（适用范围、取整规则、理想化假设）。',
  quiz: [
    {
      question: '这里填写选择题题干？',
      options: ['选项 A', '选项 B'],
      answer: 0,
      explanation: '这里填写解析。',
    },
  ],
  sources: [{ label: '这里填写教材/参考来源' }, { label: '本页交互模型、图形与文字为 KnowViz 原创实现', license: 'MIT' }],
}

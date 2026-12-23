import type { ComponentType, LazyExoticComponent } from 'react'

export const SUBJECTS = ['math', 'physics', 'chemistry', 'biology', 'geography', 'cs'] as const
export type Subject = (typeof SUBJECTS)[number]

export const STAGES = ['primary', 'junior', 'senior'] as const
export type Stage = (typeof STAGES)[number]

export const KINDS = ['lab', 'canvas', 'steps', 'embed'] as const
export type Kind = (typeof KINDS)[number]

export const SUBJECT_META: Record<Subject, { label: string; short: string; color: string; bg: string }> = {
  math: { label: '数学', short: '数', color: '#1e40af', bg: '#dbeafe' },
  physics: { label: '物理', short: '物', color: '#b91c1c', bg: '#fee2e2' },
  chemistry: { label: '化学', short: '化', color: '#7e22ce', bg: '#f3e8ff' },
  biology: { label: '生物', short: '生', color: '#166534', bg: '#dcfce7' },
  geography: { label: '地理', short: '地', color: '#155e75', bg: '#cffafe' },
  cs: { label: '信息技术', short: '信', color: '#92400e', bg: '#fef3c7' },
}

export const STAGE_META: Record<Stage, { label: string; grades: string; short: string }> = {
  primary: { label: '小学', grades: '5–6 年级', short: '小学' },
  junior: { label: '初中', grades: '7–9 年级', short: '初中' },
  senior: { label: '高中', grades: '10–12 年级', short: '高中' },
}

export const KIND_META: Record<Kind, { label: string; description: string }> = {
  lab: { label: '参数实验室', description: '拖动滑块改变参数，实时观察图像与数值变化' },
  canvas: { label: '探索画板', description: '在画板上直接拖拽几何对象探索规律' },
  steps: { label: '分步演示', description: '按步骤观看过程动画，对比每一步发生了什么' },
  embed: { label: 'PhET 仿真', description: '嵌入 PhET 交互仿真，自由操作并观察现象' },
}

export interface TextbookMapping {
  publisher: string
  volume: string
  chapter: string
}

export interface SourceRef {
  label: string
  url?: string
  license?: string
}

export interface PredictSpec {
  prompt: string
  options: string[]
  answer: number
  reveal: string
}

export interface QuizItem {
  question: string
  options: string[]
  answer: number
  explanation: string
}

export interface TopicMeta {
  title: string
  summary: string
  /** 情境引入：一两句话把知识点放进真实情境 */
  intro: string
  subject: Subject
  stage: Stage
  slug: string
  kind: Kind
  order?: number
  tags: string[]
  aliases: string[]
  textbook: TextbookMapping[]
  prerequisites?: string[]
  related?: string[]
  predict: PredictSpec
  inquiry: {
    conclusion: string
    hints?: string[]
  }
  pitfalls: string[]
  modelAssumptions: string
  quiz: QuizItem[]
  sources: SourceRef[]
  /** 嵌入页使用：关联 embeds.manifest.json 中的 id */
  embedId?: string
  /** 嵌入页使用：在线外链兜底（h5p 等） */
  embedUrl?: string
}

export interface ResolvedEmbed {
  id: string
  title: string
  simVersion: string
  url: string
  sourcePage?: string
  file: string
  sha256: string
  localSha256?: string
  size?: number
  license: string
  licenseUrl?: string
  attribution: string
  modifications: string[]
}

export type VizComponentProps = {
  /** 当前主题：light | dark，便于 Canvas/SVG 选择配色 */
  theme: 'light' | 'dark'
}

export type VizComponent = ComponentType<VizComponentProps>
export type LazyVizComponent = LazyExoticComponent<VizComponent>
export type MdxContentComponent = ComponentType<{ components?: Record<string, unknown> }>

export interface TopicEntry {
  /** "<subject>/<stage>/<slug>" */
  id: string
  meta: TopicMeta
  /** 按页懒加载的 MDX 正文组件 */
  Content: LazyExoticComponent<MdxContentComponent>
  /** 按页懒加载的自研 Viz（嵌入页为 undefined） */
  Viz?: LazyExoticComponent<VizComponent>
}

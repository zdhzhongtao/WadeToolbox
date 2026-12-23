/** 水循环分步演示纯函数模型 */

export type WaterStageId = 'evaporation' | 'transpiration' | 'condensation' | 'precipitation' | 'runoff' | 'infiltration' | 'groundwater'

export interface WaterStage {
  id: WaterStageId
  title: string
  description: string
  from: 'ocean' | 'land' | 'plant' | 'cloud' | 'mountain' | 'ground'
  to: 'ocean' | 'land' | 'plant' | 'cloud' | 'mountain' | 'ground'
  /** 属于哪种循环路径 */
  cycle: '海陆间循环' | '海上内循环' | '陆地内循环'
  /** 人类活动影响提示 */
  humanImpact?: string
}

export const STAGES: WaterStage[] = [
  {
    id: 'evaporation',
    title: '① 蒸发：海洋与地表水变成水汽',
    description:
      '在太阳辐射的作用下，海洋、湖泊和土壤中的液态水吸收热量变成水蒸气，升入高空。海洋是水汽最主要的来源，海洋蒸发量约占全球蒸发总量的 86%。',
    from: 'ocean',
    to: 'cloud',
    cycle: '海陆间循环',
    humanImpact: '围湖造田会减小水面，减少蒸发；全球变暖使蒸发加快。',
  },
  {
    id: 'transpiration',
    title: '② 植物蒸腾：绿色植物释放水汽',
    description:
      '陆地上的森林和植被通过叶片气孔把根部吸收的水分以水蒸气形式释放到大气中，这是陆地水汽的重要来源，也参与调节局部气候。',
    from: 'plant',
    to: 'cloud',
    cycle: '陆地内循环',
    humanImpact: '乱砍滥伐会削弱蒸腾作用，使局部降水减少、气候变干。',
  },
  {
    id: 'condensation',
    title: '③ 凝结：水汽上升冷却成云',
    description:
      '水汽随气流上升，温度降低，水蒸气凝结成小水滴或小冰晶，聚集形成云。凝结过程中需要凝结核。',
    from: 'cloud',
    to: 'cloud',
    cycle: '海陆间循环',
    humanImpact: '大气中的尘埃、工业排放物增多会提供更多凝结核。',
  },
  {
    id: 'precipitation',
    title: '④ 降水：云中水滴降落回地面',
    description:
      '云中的小水滴不断碰撞合并变大，当大到空气托不住时，以雨、雪、雹等形式降落到陆地或海洋。',
    from: 'cloud',
    to: 'mountain',
    cycle: '海陆间循环',
    humanImpact: '人工增雨可影响局部降水。',
  },
  {
    id: 'runoff',
    title: '⑤ 地表径流：水沿地面流回海洋',
    description:
      '降落到陆地表面的水，一部分沿地表流动，汇入溪流、江河，最终流回海洋，形成地表径流。这是人类最容易利用的水资源部分。',
    from: 'mountain',
    to: 'ocean',
    cycle: '海陆间循环',
    humanImpact: '修建水库可调节径流的季节变化；植被破坏会加剧水土流失。',
  },
  {
    id: 'infiltration',
    title: '⑥ 下渗与地下径流：水进入土壤和岩层',
    description:
      '另一部分降水渗入土壤和岩石孔隙，形成地下水，在重力作用下缓慢流动，最终也可汇入河流或海洋。',
    from: 'land',
    to: 'ground',
    cycle: '海陆间循环',
    humanImpact: '城市地面硬化会减少下渗，导致地表径流增加、内涝风险上升。',
  },
]

export const SPEED_MIN = 0.5
export const SPEED_MAX = 2
export const SPEED_STEP = 0.25
export const DEFAULT_SPEED = 1
export const DEFAULT_STAGE = 0

export function snapSpeed(raw: number): number {
  if (!Number.isFinite(raw)) return DEFAULT_SPEED
  const clamped = Math.min(SPEED_MAX, Math.max(SPEED_MIN, raw))
  return Math.round(clamped / SPEED_STEP) * SPEED_STEP
}

export function stageIndex(raw: number): number {
  if (!Number.isFinite(raw)) return 0
  return Math.min(STAGES.length - 1, Math.max(0, Math.round(raw)))
}

export function cycleSummary(): string {
  return '水循环把海洋、陆地、大气中的水联系起来，使淡水资源不断得到补充更新；海上内循环水量最大，海陆间循环使陆地淡水得到持续补给，陆地内循环水量最小。'
}

export function humanConclusion(): string {
  return '人类活动主要影响地表径流、下渗和蒸发等环节：植树造林能增加下渗与蒸腾、涵养水源；修建水库可调节径流季节分配；过度抽取地下水会导致地面沉降。'
}

export function formatStepLabel(index: number): string {
  return `${index + 1} / ${STAGES.length}`
}

export function parseWaterParams(params: URLSearchParams): { stage: number; speed: number } {
  const rawStage = params.get('stage')
  const rawSpeed = params.get('speed')
  const stage = rawStage !== null && rawStage !== '' && Number.isFinite(Number(rawStage)) ? stageIndex(Number(rawStage)) : DEFAULT_STAGE
  const speed = rawSpeed !== null && rawSpeed !== '' && Number.isFinite(Number(rawSpeed)) ? snapSpeed(Number(rawSpeed)) : DEFAULT_SPEED
  return { stage, speed }
}

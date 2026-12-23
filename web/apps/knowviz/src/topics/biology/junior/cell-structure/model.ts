/** 细胞结构与显微镜探索画板的纯函数模型 */

export type CellType = 'plant' | 'animal'

export interface Organelle {
  id: string
  name: string
  function: string
  /** 是否存在于对应细胞类型 */
  plant: boolean
  animal: boolean
}

export const ORGANELLES: Organelle[] = [
  {
    id: 'cell-wall',
    name: '细胞壁',
    function: '位于植物细胞最外层，起保护和支持作用，使细胞具有固定的形状；动物细胞没有细胞壁。',
    plant: true,
    animal: false,
  },
  {
    id: 'cell-membrane',
    name: '细胞膜',
    function: '紧贴细胞壁内侧（动物细胞的最外层），保护细胞内部，并控制物质进出细胞。',
    plant: true,
    animal: true,
  },
  {
    id: 'cytoplasm',
    name: '细胞质',
    function: '细胞膜以内、细胞核以外的部分，能够缓慢流动，是许多生命活动进行的场所。',
    plant: true,
    animal: true,
  },
  {
    id: 'nucleus',
    name: '细胞核',
    function: '内含遗传物质（DNA），是细胞生命活动的控制中心，控制着生物的发育和遗传。',
    plant: true,
    animal: true,
  },
  {
    id: 'vacuole',
    name: '液泡',
    function: '植物细胞中较大的液泡内含有细胞液，溶解着糖分、色素等多种物质；动物细胞一般没有大液泡。',
    plant: true,
    animal: false,
  },
  {
    id: 'chloroplast',
    name: '叶绿体',
    function: '植物绿色部分细胞中的能量转换器，内含叶绿素，能把光能转化为化学能，进行光合作用。',
    plant: true,
    animal: false,
  },
  {
    id: 'mitochondria',
    name: '线粒体',
    function: '动植物细胞共有的能量转换器，通过呼吸作用把有机物中的化学能释放出来供细胞利用。',
    plant: true,
    animal: true,
  },
]

export const CELL_TYPES: Record<CellType, { label: string; description: string; cellDiameterMicrons: number }> = {
  plant: {
    label: '植物细胞',
    description: '有细胞壁、叶绿体和大液泡，形态比较规则。',
    cellDiameterMicrons: 100,
  },
  animal: {
    label: '动物细胞',
    description: '没有细胞壁、叶绿体和大液泡，形态不规则。',
    cellDiameterMicrons: 60,
  },
}

export const EYEPIECES = [5, 10, 16] as const
export const OBJECTIVES = [4, 10, 40] as const
export type Eyepiece = (typeof EYEPIECES)[number]
export type Objective = (typeof OBJECTIVES)[number]

/** 简化假设：目镜 10× 时视场数 FN = 18 mm，视野直径(µm) = 180000 / (目镜倍数 × 物镜倍数) */
export const FIELD_CONSTANT_UM = 180_000

export function organellesFor(cellType: CellType): Organelle[] {
  return ORGANELLES.filter((o) => (cellType === 'plant' ? o.plant : o.animal))
}

export function findOrganelle(cellType: CellType, id: string): Organelle {
  const list = organellesFor(cellType)
  return list.find((o) => o.id === id) ?? list[0]
}

export function snapEyepiece(raw: number): Eyepiece {
  return (EYEPIECES as readonly number[]).includes(raw) ? (raw as Eyepiece) : 10
}

export function snapObjective(raw: number): Objective {
  return (OBJECTIVES as readonly number[]).includes(raw) ? (raw as Objective) : 10
}

export function totalMagnification(eyepiece: number, objective: number): number {
  return eyepiece * objective
}

export function fieldDiameterMicrons(eyepiece: number, objective: number): number {
  const total = totalMagnification(eyepiece, objective)
  return Math.round((FIELD_CONSTANT_UM / total) * 10) / 10
}

/** 视野直径方向大约能并排容纳多少个细胞 */
export function cellsAcross(fieldMicrons: number, cellType: CellType): number {
  return Math.floor(fieldMicrons / CELL_TYPES[cellType].cellDiameterMicrons)
}

/** 把拖动偏移夹紧到 [-1, 1] 并保留两位小数 */
export function clampOffset(value: number): number {
  if (!Number.isFinite(value)) return 0
  const clamped = Math.min(1, Math.max(-1, value))
  return Math.round(clamped * 100) / 100
}

export function parseCellType(raw: string | null | undefined): CellType {
  return raw === 'animal' ? 'animal' : 'plant'
}

export function formatNumber(value: number, digits = 1): string {
  if (!Number.isFinite(value)) return '—'
  const v = Number(value.toFixed(digits))
  return Object.is(v, -0) ? '0' : String(v)
}

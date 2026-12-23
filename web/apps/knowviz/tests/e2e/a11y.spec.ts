import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * 无障碍检查：使用 axe-core 对首页与 4 个样板页（4 类形态）进行 WCAG 2.0/2.1 A/AA 扫描。
 */
const PAGES = [
  { name: '首页', hash: '#/', heading: null },
  { name: '勾股定理（探索画板）', hash: '#/math/junior/pythagorean', heading: '勾股定理' },
  { name: '二次函数（参数实验室 / Mafs）', hash: '#/math/junior/quadratic-function', heading: '二次函数图像与系数' },
  { name: '一次函数（参数实验室 / Mafs）', hash: '#/math/junior/linear-function', heading: '一次函数中 k 与 b 的作用' },
  { name: '三角函数与单位圆（参数实验室 / Mafs）', hash: '#/math/senior/unit-circle', heading: '三角函数与单位圆' },
  { name: '排序算法（分步演示）', hash: '#/cs/senior/sorting', heading: '排序算法可视化' },
  { name: '递归调用栈（分步演示）', hash: '#/cs/senior/recursion', heading: '递归调用栈' },
  { name: '光合作用（分步演示）', hash: '#/biology/junior/photosynthesis', heading: '光合作用' },
  { name: '细胞结构与显微镜（探索画板）', hash: '#/biology/junior/cell-structure', heading: '细胞结构与显微镜' },
  { name: '地球公转与四季（分步演示）', hash: '#/geography/junior/earth-revolution', heading: '地球公转与四季' },
  { name: '水循环（分步演示）', hash: '#/geography/junior/water-cycle', heading: '水循环' },
  { name: '凸透镜成像（PhET 嵌入）', hash: '#/physics/junior/convex-lens', heading: '凸透镜成像' },
  { name: '欧姆定律（PhET 嵌入）', hash: '#/physics/junior/ohms-law', heading: '欧姆定律与串并联电路' },
  { name: '杠杆平衡（PhET 嵌入）', hash: '#/physics/junior/lever-balance', heading: '杠杆平衡' },
  { name: '酸碱 pH 与指示剂（PhET 嵌入）', hash: '#/chemistry/junior/acid-base-ph', heading: '酸碱 pH 与指示剂' },
  { name: '化学方程式配平（PhET 嵌入）', hash: '#/chemistry/junior/balancing-equations', heading: '化学方程式配平' },
]

for (const p of PAGES) {
  test(`axe 无障碍检查：${p.name}`, async ({ page }) => {
    await page.goto(`/${p.hash}`)
    if (p.heading) {
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(p.heading)
    }
    // 等待懒加载的 Viz / MDX 渲染完成
    await page.waitForLoadState('networkidle')
    await expect(page.locator('main')).toBeVisible()

    const results = await new AxeBuilder({ page })
      .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
      // 嵌入的 PhET iframe 是第三方黑盒（CC BY-NC 4.0），其内部 DOM 不在本站控制范围
      .exclude('iframe')
      .analyze()

    const summary = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      help: v.help,
      nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
    }))
    expect(summary, JSON.stringify(summary, null, 2)).toEqual([])
  })
}

test('axe 无障碍检查：暗色主题（首页与勾股定理）', async ({ page }) => {
  await page.goto('/knowviz/#/')
  await page.getByRole('button', { name: '切换到暗色主题' }).click()
  await expect(page.locator('html')).toHaveClass(/dark/)
  await page.waitForLoadState('networkidle')

  const homeResults = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  const homeSummary = homeResults.violations.map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
  expect(homeSummary, JSON.stringify(homeSummary, null, 2)).toEqual([])

  await page.goto('/knowviz/#/math/junior/pythagorean')
  await expect(page.getByRole('heading', { name: '勾股定理探索画板' })).toBeVisible()
  await page.waitForLoadState('networkidle')
  const topicResults = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .exclude('iframe')
    .analyze()
  const topicSummary = topicResults.violations.map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
  expect(topicSummary, JSON.stringify(topicSummary, null, 2)).toEqual([])
})

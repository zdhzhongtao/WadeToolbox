import { expect, test } from '@playwright/test'

/**
 * 冒烟测试：首页、四类形态样板页、搜索、主题/投影、收藏、URL 参数分享、导出、缺失嵌入降级。
 */

test.describe('首页与导航', () => {
  test('首页加载、显示 4 个知识点并可按学科筛选', async ({ page }) => {
    await page.goto('/knowviz/')
    await expect(page.getByRole('heading', { level: 1 })).toContainText('实验')
    await expect(page.getByRole('link', { name: /勾股定理/ })).toBeVisible()
    await expect(page.getByRole('link', { name: /二次函数图像与系数/ })).toBeVisible()
    await expect(page.getByRole('link', { name: /排序算法可视化/ })).toBeVisible()
    await expect(page.getByRole('link', { name: /凸透镜成像/ })).toBeVisible()

    await page.getByRole('button', { name: /^数学/ }).click()
    await expect(page.getByRole('link', { name: /勾股定理/ })).toBeVisible()
    await expect(page.getByRole('link', { name: /凸透镜成像/ })).toHaveCount(0)
  })

  test('搜索支持标题与拼音首字母', async ({ page }) => {
    await page.goto('/knowviz/')
    const search = page.getByRole('combobox', { name: '搜索知识点' })
    await search.fill('ggdl')
    await expect(page.getByRole('option', { name: /勾股定理/ })).toBeVisible()
    await page.getByRole('option', { name: /勾股定理/ }).click()
    await expect(page).toHaveURL(/#\/math\/junior\/pythagorean/)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('勾股定理')

    await search.fill('凸透镜')
    await expect(page.getByRole('option', { name: /凸透镜成像/ })).toBeVisible()
  })

  test('亮暗主题与投影模式可切换并持久化', async ({ page }) => {
    await page.goto('/knowviz/')
    const html = page.locator('html')
    const before = await html.getAttribute('class')
    await page.getByRole('button', { name: /切换到(暗|亮)色主题/ }).click()
    await expect(html).not.toHaveClass(before ?? '')
    await page.getByRole('button', { name: '投影模式' }).click()
    await expect(html).toHaveClass(/projector/)
    await page.reload()
    await expect(html).toHaveClass(/projector/)
  })
})

test.describe('自研页：勾股定理（探索画板）', () => {
  test('滑块实时更新数值、预设、URL 参数与导出', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/pythagorean')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('勾股定理')
    await expect(page.getByRole('heading', { name: '勾股定理探索画板' })).toBeVisible()
    await expect(page.getByText('3² + 4² = 9 + 16 = 25 = 5²', { exact: true })).toBeVisible()

    // 预设 5·12·13
    await page.getByRole('button', { name: '5 · 12 · 13' }).click()
    await expect(page.getByText('5² + 12² = 25 + 144 = 169 = 13²', { exact: true })).toBeVisible()
    await expect(page).toHaveURL(/a=5/)
    await expect(page).toHaveURL(/b=12/)

    // 刷新后 URL 参数仍保留
    await page.reload()
    await expect(page.getByText('5² + 12² = 25 + 144 = 169 = 13²', { exact: true })).toBeVisible()

    // 重置
    await page.getByRole('button', { name: '重置' }).click()
    await expect(page.getByText('3² + 4² = 9 + 16 = 25 = 5²', { exact: true })).toBeVisible()

    // 滑块
    const slider = page.getByLabel('直角边 a')
    await slider.focus()
    await slider.press('ArrowRight')
    await expect(page.getByText('3.5² + 4² = 12.25 + 16 = 28.25 = 5.32²', { exact: true })).toBeVisible()

    // 导出 SVG
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 SVG 矢量图' }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toBe('pythagorean.svg')

    // 导出 PNG
    const pngPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 PNG 图片' }).click()
    const png = await pngPromise
    expect(png.suggestedFilename()).toBe('pythagorean.png')
  })

  test('画布支持拖动手柄改变直角边', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/pythagorean')
    const svg = page.locator('svg[aria-label^="勾股定理几何画板"]')
    await expect(svg).toBeVisible()
    await svg.scrollIntoViewIfNeeded()
    const box = await svg.boundingBox()
    expect(box).not.toBeNull()
    if (!box) return
    // 取手柄 A 圆点的实际屏幕位置（scrollIntoView 之后坐标都在视口内）
    const handle = await page.evaluate(() => {
      const el = document.querySelector('svg[aria-label^="勾股定理几何画板"]')
      if (!el) return null
      const target = el.querySelector('circle')
      if (!target) return null
      const r = target.getBoundingClientRect()
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 }
    })
    expect(handle).not.toBeNull()
    if (!handle) return
    expect(handle.x).toBeGreaterThan(0)
    expect(handle.x).toBeLessThan(1280)
    expect(handle.y).toBeGreaterThan(0)
    expect(handle.y).toBeLessThan(900)

    await page.mouse.move(handle.x, handle.y)
    await page.mouse.down()
    await expect(page.getByText('正在拖动 A 点……')).toBeVisible()
    await page.mouse.move(handle.x + 70, handle.y, { steps: 6 })
    await page.mouse.up()
    await expect(page).toHaveURL(/a=/)
    const formula = await page.locator('p.font-mono').first().textContent()
    expect(formula).not.toBe('3² + 4² = 9 + 16 = 25 = 5²')
  })

  test('收藏与猜一猜、小测交互', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/pythagorean')
    const favToggle = page.getByRole('button', { name: '收藏', exact: true })
    await favToggle.click()
    await expect(page.getByRole('button', { name: '已收藏', exact: true })).toBeVisible()
    await page.getByRole('button', { name: /个收藏/ }).click()
    await expect(page.getByRole('link', { name: /勾股定理/ }).first()).toBeVisible()
    await page.keyboard.press('Escape')

    // 猜一猜
    await page.getByLabel('也扩大到原来的 2 倍').check()
    await page.getByRole('button', { name: '揭晓答案' }).click()
    await expect(page.getByText('预测正确！')).toBeVisible()

    // 小测
    await page.getByLabel('13', { exact: true }).check()
    await page.getByRole('button', { name: '检查答案' }).first().click()
    await expect(page.getByText('回答正确！')).toBeVisible()
  })
})

test.describe('Mafs 页：二次函数（参数实验室）', () => {
  test('滑块与预设更新解析式和顶点式', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/quadratic-function')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('二次函数图像与系数')
    await expect(page.getByText('y = x² − 2x − 3').first()).toBeVisible()
    await expect(page.locator('.MafsView')).toBeVisible()

    await page.getByRole('button', { name: '两个实数根' }).click()
    await expect(page.getByText('y = x² − 4x + 3').first()).toBeVisible()
    await expect(page.getByText('y = (x − 2)² − 1').first()).toBeVisible()

    // 改变 a 为负：拖动滑块到最小值 -3
    const aSlider = page.getByLabel('二次项系数 a')
    await aSlider.focus()
    for (let i = 0; i < 12; i++) await aSlider.press('ArrowLeft')
    await expect(page.getByText('开口向下').first()).toBeVisible()

    // 导出 SVG
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 SVG 矢量图' }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toBe('quadratic.svg')
  })
})

test.describe('分步演示页：排序算法', () => {
  test('单步、播放与算法切换更新步骤说明', async ({ page }) => {
    await page.goto('/knowviz/#/cs/senior/sorting')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('排序算法可视化')
    await expect(page.getByText(/第 1 \/ \d+ 步/)).toBeVisible()

    const status = page.getByRole('status').filter({ hasText: '当前数组' })
    await expect(status).toContainText('开始冒泡排序')

    await page.getByRole('button', { name: '下一步' }).click()
    await expect(page.getByText(/第 2 \/ \d+ 步/)).toBeVisible()
    await expect(page).toHaveURL(/step=1/)

    // 切换算法
    await page.getByRole('button', { name: /选择排序/ }).click()
    await expect(page.getByText(/第 1 \/ \d+ 步/)).toBeVisible()
    await expect(status).toContainText('开始选择排序')

    // 跳到末尾
    const progress = page.getByLabel('步骤进度')
    await progress.focus()
    await progress.press('End')
    await expect(status).toContainText('排序完成')

    // 空格键重播 + 暂停
    await page.getByRole('button', { name: '上一步' }).click()
    await page.locator('body').click({ position: { x: 5, y: 5 } })
    await page.keyboard.press('Space')
    await expect(page.getByRole('button', { name: /暂停/ })).toBeVisible()
    await page.getByRole('button', { name: /暂停/ }).click()
  })
})

test.describe('嵌入页：凸透镜成像（PhET）', () => {
  test('本地嵌入 iframe 加载并显示署名与修改声明', async ({ page }) => {
    await page.goto('/knowviz/#/physics/junior/convex-lens')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('凸透镜成像')
    const iframe = page.locator('iframe[title*="交互仿真"]')
    await expect(iframe).toBeVisible({ timeout: 15_000 })
    const src = await iframe.getAttribute('src')
    expect(src).toContain('embeds/phet/geometric-optics/geometric-optics_zh_CN.html')

    await expect(page.getByText('CC BY-NC 4.0').first()).toBeVisible()
    await expect(page.getByText(/已移除统计脚本/).first()).toBeVisible()
    await expect(page.getByRole('button', { name: '新窗口打开' })).toBeVisible()
    await expect(page.getByRole('button', { name: '全屏' })).toBeVisible()

    // 原理讲解与小测独立可读
    await expect(page.getByRole('heading', { name: '原理讲解' })).toBeVisible()
    await expect(page.getByRole('heading', { name: '即时小测' })).toBeVisible()
    // KaTeX 公式已渲染
    await expect(page.locator('.katex').first()).toBeVisible()
  })

  test('本地嵌入缺失时给出降级提示，讲解与小测仍可读', async ({ page }) => {
    // 拦截本地仿真文件，模拟尚未执行 npm run fetch:embeds
    await page.route('**/embeds/phet/**', (route) =>
      route.fulfill({ status: 200, contentType: 'text/html', body: '<!doctype html><title>SPA fallback</title>' }),
    )
    await page.goto('/knowviz/#/physics/junior/convex-lens')
    await expect(page.getByText('本地仿真文件暂不可用')).toBeVisible()
    await expect(page.getByRole('button', { name: /打开 PhET 在线版/ })).toBeVisible()
    await expect(page.getByRole('heading', { name: '原理讲解' })).toBeVisible()
    await expect(page.getByText('检查答案').first()).toBeVisible()
  })
})

test.describe('M2 自研页：一次函数与单位圆（Mafs 参数实验室）', () => {
  test('一次函数：预设与滑块更新解析式、截距与象限', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/linear-function')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('一次函数中 k 与 b 的作用')
    await expect(page.locator('.MafsView')).toBeVisible()
    await expect(page.getByText('y = 2x − 3').first()).toBeVisible()

    await page.getByRole('button', { name: '下降且交 y 轴正半轴' }).click()
    await expect(page.getByText('y = −x + 3').first()).toBeVisible()
    await expect(page.getByText('第一、二、四').first()).toBeVisible()
    await expect(page).toHaveURL(/k=-1/)
    await expect(page).toHaveURL(/b=3/)

    await page.reload()
    await expect(page.getByText('y = −x + 3').first()).toBeVisible()

    const kSlider = page.getByLabel('斜率 k')
    await kSlider.focus()
    await kSlider.press('ArrowRight')
    await expect(page.getByText('y = −0.75x + 3').first()).toBeVisible()
  })

  test('单位圆：特殊角预设显示精确值与 tan 不存在', async ({ page }) => {
    await page.goto('/knowviz/#/math/senior/unit-circle')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('三角函数与单位圆')
    await expect(page.locator('.MafsView')).toBeVisible()
    await expect(page.getByText('0.5').first()).toBeVisible()
    await expect(page.getByText('π/6').first()).toBeVisible()

    await page.getByRole('button', { name: '90°', exact: true }).click()
    await expect(page.getByText('不存在').first()).toBeVisible()
    await expect(page).toHaveURL(/deg=90/)

    await page.getByRole('button', { name: '180°', exact: true }).click()
    await expect(page.getByText('π', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('坐标轴上').first()).toBeVisible()

    // 导出 SVG
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 SVG 矢量图' }).click()
    expect((await downloadPromise).suggestedFilename()).toBe('unit-circle.svg')
  })
})

test.describe('M2 自研页：光合作用与细胞结构', () => {
  test('光合作用：分步、播放与光照/CO₂ 限制因素', async ({ page }) => {
    await page.goto('/knowviz/#/biology/junior/photosynthesis')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('光合作用')
    await expect(page.getByText(/第 1 \/ 6 步/)).toBeVisible()

    await page.getByRole('button', { name: '下一步' }).click()
    await expect(page.getByText(/第 2 \/ 6 步/)).toBeVisible()
    await expect(page).toHaveURL(/step=1/)

    await page.getByRole('button', { name: '夜晚无光' }).click()
    await expect(page.getByText('停止').first()).toBeVisible()
    await expect(page.getByText(/停止光合作用/).first()).toBeVisible()

    await page.getByRole('button', { name: '阴天弱光' }).click()
    await expect(page.getByText('光照', { exact: true }).first()).toBeVisible()
    await expect(page.getByText('30%').first()).toBeVisible()

    await page.getByRole('button', { name: '播放' }).click()
    await expect(page.getByRole('button', { name: /暂停/ })).toBeVisible()
    await page.getByRole('button', { name: /暂停/ }).click()
  })

  test('细胞结构：切换细胞类型、选择结构、显微镜倍数与装片拖动', async ({ page }) => {
    await page.goto('/knowviz/#/biology/junior/cell-structure')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('细胞结构与显微镜')
    const svg = page.locator('svg[aria-label^="显微镜圆形视野"]')
    await expect(svg).toBeVisible()

    // 植物细胞默认选中细胞核
    await expect(page.getByText('内含遗传物质').first()).toBeVisible()
    // 选中叶绿体
    await page.getByRole('button', { name: '叶绿体', exact: true }).click()
    await expect(page.getByText(/把光能转化为化学能/).first()).toBeVisible()

    // 切换动物细胞：叶绿体按钮消失
    await page.getByRole('button', { name: '动物细胞' }).click()
    await expect(page.getByRole('button', { name: '叶绿体', exact: true })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '细胞壁', exact: true })).toHaveCount(0)

    // 显微镜倍数
    await page.getByRole('button', { name: '40×', exact: true }).click()
    await expect(page.getByText('400 倍').first()).toBeVisible()
    await expect(page.getByText(/≈ 450 µm/).first()).toBeVisible()

    // 导出 SVG
    const downloadPromise = page.waitForEvent('download')
    await page.getByRole('button', { name: '导出 SVG 矢量图' }).click()
    expect((await downloadPromise).suggestedFilename()).toBe('cell-structure.svg')

    // 视野内拖动装片
    await svg.scrollIntoViewIfNeeded()
    const box = await svg.boundingBox()
    expect(box).not.toBeNull()
    if (!box) return
    const cx = box.x + box.width / 2
    const cy = box.y + box.height / 2
    await page.mouse.move(cx, cy)
    await page.mouse.down()
    await page.mouse.move(cx + 30, cy + 20, { steps: 5 })
    await page.mouse.up()
    await expect(page).toHaveURL(/ox=/)
  })
})

test.describe('M2 自研页：地球公转、水循环与递归调用栈（分步演示）', () => {
  test('地球公转：节气预设、滑块与南半球季节', async ({ page }) => {
    await page.goto('/knowviz/#/geography/junior/earth-revolution')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('地球公转与四季')
    await expect(page.getByText(/第 1 \/ 5 步/)).toBeVisible()

    await page.getByRole('button', { name: '夏至', exact: true }).click()
    await expect(page.getByText(/北半球为夏季/).first()).toBeVisible()
    await expect(page.getByText(/73\.5°/).first()).toBeVisible()

    await page.getByRole('button', { name: '冬至', exact: true }).click()
    await expect(page.getByText(/北半球为冬季/).first()).toBeVisible()
    await expect(page.getByText(/26\.5°/).first()).toBeVisible()

    await page.getByRole('button', { name: /悉尼/ }).click()
    await expect(page.getByText('冬季').first()).toBeVisible()

    const slider = page.getByLabel('公转位置角')
    await slider.focus()
    await slider.press('ArrowRight')
    await expect(page).toHaveURL(/angle=/)
  })

  test('水循环：步骤切换、速度与播放', async ({ page }) => {
    await page.goto('/knowviz/#/geography/junior/water-cycle')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('水循环')
    await expect(page.getByText(/第 1 \/ 6 步/)).toBeVisible()
    await expect(page.getByText(/海洋蒸发量约占全球蒸发总量/).first()).toBeVisible()

    await page.getByRole('button', { name: '④ 降水' }).click()
    await expect(page.getByText(/第 4 \/ 6 步/)).toBeVisible()
    await expect(page.getByText(/云中的小水滴不断碰撞合并/).first()).toBeVisible()

    await page.getByRole('button', { name: '⑤ 地表径流' }).click()
    await expect(page.getByText(/海陆间循环/).first()).toBeVisible()

    await page.getByRole('button', { name: '播放' }).click()
    await expect(page.getByRole('button', { name: /暂停/ })).toBeVisible()
    await page.getByRole('button', { name: /暂停/ }).click()

    await page.getByRole('button', { name: '下一步' }).click()
    await expect(page.getByText(/第 6 \/ 6 步/)).toBeVisible()
    await expect(page.getByText(/下渗与地下径流/).first()).toBeVisible()
  })

  test('递归调用栈：阶乘/斐波那契/汉诺塔切换与单步', async ({ page }) => {
    await page.goto('/knowviz/#/cs/senior/recursion')
    await expect(page.getByRole('heading', { level: 1 })).toHaveText('递归调用栈')
    await expect(page.getByText(/第 1 \/ \d+ 步/)).toBeVisible()
    await expect(page.getByText('4! = 24').first()).toBeVisible()

    await page.getByRole('button', { name: '下一步' }).click()
    await expect(page.getByText(/第 2 \/ \d+ 步/)).toBeVisible()
    await expect(page.getByText('factorial(4)').first()).toBeVisible()

    await page.getByRole('button', { name: '斐波那契', exact: true }).click()
    await expect(page.getByText('fibonacci(4) = 3').first()).toBeVisible()
    await expect(page.getByText(/重复子问题/).first()).toBeVisible()

    await page.getByRole('button', { name: '汉诺塔', exact: true }).click()
    await expect(page.getByText('hanoi(4) 共移动 15 次').first()).toBeVisible()

    await page.getByRole('button', { name: '3', exact: true }).click()
    await expect(page.getByText('hanoi(3) 共移动 7 次').first()).toBeVisible()

    const progress = page.getByLabel('步骤进度')
    await progress.focus()
    await progress.press('End')
    await expect(page.getByText(/完成，累计移动 7 次/).first()).toBeVisible()
  })
})

test.describe('M2 嵌入页：欧姆定律、杠杆平衡、酸碱 pH、化学方程式配平（PhET）', () => {
  const embeds = [
    { name: '欧姆定律', hash: '#/physics/junior/ohms-law', heading: '欧姆定律与串并联电路', embedId: 'circuit-construction-kit-dc' },
    { name: '杠杆平衡', hash: '#/physics/junior/lever-balance', heading: '杠杆平衡', embedId: 'balancing-act' },
    { name: '酸碱 pH', hash: '#/chemistry/junior/acid-base-ph', heading: '酸碱 pH 与指示剂', embedId: 'acid-base-solutions' },
    { name: '化学方程式配平', hash: '#/chemistry/junior/balancing-equations', heading: '化学方程式配平', embedId: 'balancing-chemical-equations' },
  ]
  for (const e of embeds) {
    test(`${e.name}：本地 PhET 嵌入加载并显示署名与修改声明`, async ({ page }) => {
      await page.goto(`/${e.hash}`)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(e.heading)
      const iframe = page.locator('iframe[title*="交互仿真"]')
      await expect(iframe).toBeVisible({ timeout: 15_000 })
      const src = await iframe.getAttribute('src')
      expect(src).toContain(`embeds/phet/${e.embedId}/`)
      await expect(page.getByText('CC BY-NC 4.0').first()).toBeVisible()
      await expect(page.getByText(/已移除统计脚本/).first()).toBeVisible()
      await expect(page.getByRole('heading', { name: '原理讲解' })).toBeVisible()
      await expect(page.getByRole('heading', { name: '即时小测' })).toBeVisible()
    })
  }
})

test.describe('移动端 375px 触控目标', () => {
  test.use({ viewport: { width: 375, height: 812 } })

  test('主要交互控件高度 ≥ 44px 且无横向溢出', async ({ page }) => {
    await page.goto('/knowviz/#/math/junior/pythagorean')
    await expect(page.getByRole('heading', { name: '勾股定理探索画板' })).toBeVisible()

    const tooSmall = await page.evaluate(() => {
      const selectors = [
        'button',
        'input[type="range"]',
        'input[type="search"]',
        'input[type="radio"]',
        'summary',
      ]
      const bad: { text: string; h: number }[] = []
      for (const el of Array.from(document.querySelectorAll<HTMLElement>(selectors.join(',')))) {
        const style = getComputedStyle(el)
        if (style.display === 'none' || style.visibility === 'hidden') continue
        const rect = el.getBoundingClientRect()
        if (rect.width === 0 || rect.height === 0) continue
        // 单选框本身 16px，但外层 label 是 ≥44px 的触控目标
        if (el.tagName === 'INPUT' && (el as HTMLInputElement).type === 'radio') continue
        if (rect.height < 44) bad.push({ text: (el.textContent || el.getAttribute('aria-label') || el.tagName).trim().slice(0, 24), h: Math.round(rect.height) })
      }
      return bad
    })
    expect(tooSmall).toEqual([])

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow).toBeLessThanOrEqual(1)

    // 画布 touch-action: none
    const touchAction = await page.locator('svg[aria-label^="勾股定理几何画板"]').evaluate((el) => getComputedStyle(el).touchAction)
    expect(touchAction).toBe('none')
  })
})

test.describe('未知路由', () => {
  test('未收录的知识点路径给出提示，未知路径显示 404', async ({ page }) => {
    await page.goto('/knowviz/#/unknown/path/here')
    await expect(page.getByRole('heading', { name: '未找到这个知识点' })).toBeVisible()
    await page.getByRole('link', { name: '返回首页' }).click()
    await expect(page).toHaveURL(/#\/$/)

    await page.goto('/knowviz/#/a/b')
    await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
    await page.getByRole('link', { name: '返回首页' }).click()
    await expect(page).toHaveURL(/#\/$/)
  })
})

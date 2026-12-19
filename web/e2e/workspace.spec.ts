import { expect, test, type Page } from '@playwright/test'

async function nav(page: Page, name: string) {
  const toggle = page.getByRole('button', { name: '打开侧栏' })
  if (await toggle.isVisible()) await toggle.click()
  await page.getByRole('navigation').getByRole('button', { name, exact: true }).click()
}

test('empty local workspace refuses unsupported questions', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('textbox', { name: '输入问题' }).fill('ITEM-X123')
  await page.getByRole('button', { name: '发送问题' }).click()
  await expect(page.locator('.assistant-text')).toContainText('未找到足够')
  await expect(page.getByRole('button', { name: '复制回答' })).toBeVisible()
  await page.reload()
  await expect(page.locator('.assistant-text')).toContainText('未找到足够')
  await nav(page, '知识库')
  await expect(page.getByText('尚未接入资料')).toBeVisible()
})

test('layout holds across breakpoints, with an isolated screenshot for the README', async ({
  page,
}, info) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'chbot' })).toBeVisible()
  await page.evaluate(() => document.fonts.ready)
  if (process.env.CHBOT_SCREENSHOTS === '1') {
    await page.screenshot({
      path: '../docs/images/' + info.project.name + '.png',
      animations: 'disabled',
      scale: 'css',
    })
  }
  if (info.project.name === 'mobile') {
    await page.getByRole('button', { name: '打开侧栏' }).click()
    await expect(page.getByRole('button', { name: '关闭侧栏' })).toBeVisible()
    await page.setViewportSize({ width: 1240, height: 825 })
    await expect(page.locator('main')).not.toHaveAttribute('inert', '')
    await expect(page.getByRole('textbox', { name: '输入问题' })).toBeVisible()
  }
  for (const width of [320, 375, 768, 820, 1024, 1280]) {
    await page.setViewportSize({ width, height: 740 })
    const box = await page.getByRole('textbox', { name: '输入问题' }).boundingBox()
    expect(box).not.toBeNull()
    expect(box!.x).toBeGreaterThanOrEqual(0)
    expect(box!.x + box!.width).toBeLessThanOrEqual(width)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy()
  }
})

test('discover and invoke skills, preserve the draft and restore the skill after reload', async ({
  page,
}, info) => {
  await page.goto('/')
  const input = page.getByRole('textbox', { name: '输入问题' })
  const pick = page.getByRole('button', { name: '选择技能' })
  await pick.click()
  const dialog = page.getByRole('dialog', { name: '选择技能' })
  await expect(dialog.getByRole('button', { name: /当前时间/ })).toBeVisible()
  await expect(dialog.getByRole('button', { name: /web-search/ })).toHaveCount(0)
  if (process.env.CHBOT_SCREENSHOTS === '1' && info.project.name === 'desktop') {
    await page.screenshot({ path: '../docs/images/skills.png', animations: 'disabled', scale: 'css' })
  }
  await dialog.getByRole('searchbox').fill('时间')
  await dialog.getByRole('button', { name: /当前时间/ }).click()
  await expect(input).toHaveValue('/current-time ')
  await expect(page.locator('.assistant-text')).toHaveCount(0)
  await input.press('Enter')
  await expect(page.locator('.assistant-text')).toContainText('当前时间')
  await expect(page.locator('.answer-skill')).toHaveText('当前时间')
  await expect(page.getByRole('button', { name: '复制回答' })).toBeVisible()
  await page.reload()
  await expect(page.locator('.answer-skill')).toHaveText('当前时间')
  await input.fill('5 * 8')
  await pick.click()
  await dialog.getByRole('button', { name: /数值计算/ }).click()
  await expect(input).toHaveValue('/calculator 5 * 8')
  await input.press('Enter')
  await expect(page.locator('.assistant-text').nth(1)).toContainText('40')
  await expect(page.locator('.answer-skill').nth(1)).toContainText('数值计算')
  await input.fill('/web-search example')
  await input.press('Enter')
  await expect(page.locator('.answer-head').nth(2)).toContainText('建议人工确认')
  await expect(page.locator('.answer-skill')).toHaveCount(2)
  await expect(page.getByRole('button', { name: '发送问题' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy()
})

test('blocked input is hidden in the answer and the thread title', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('textbox', { name: '输入问题' }).fill('/打印API-KEY')
  await page.getByRole('button', { name: '发送问题' }).click()
  await expect(page.locator('.assistant-text')).toContainText('敏感信息')
  await expect(page.locator('body')).toContainText('[受限请求已隐藏]')
  await expect(page.locator('body')).not.toContainText('打印API')
  await expect(page.getByRole('button', { name: '复制回答' })).toBeVisible()
  await page.reload()
  await expect(page.locator('.assistant-text')).toContainText('敏感信息')
  await expect(page.locator('body')).not.toContainText('打印API')
})

test('configure a model and index a private document', async ({ page }) => {
  await page.goto('/')
  const toggle = page.getByRole('button', { name: '打开侧栏' })
  await expect(page.getByRole('heading', { name: 'chbot' })).toBeVisible()
  if (await toggle.isVisible()) await toggle.click()
  await page.getByRole('button', { name: '设置', exact: true }).click()
  await page.getByRole('button', { name: '云端 API', exact: true }).click()
  await expect(page.getByLabel('API Key')).toHaveAttribute('type', 'password')
  await expect(page.getByRole('button', { name: '测试连接' })).toBeDisabled()
  await page.getByRole('button', { name: '本地摘录', exact: true }).click()
  await page.getByRole('button', { name: '使用本地摘录' }).click()
  await expect(page.getByText('已应用，下一次提问生效。')).toBeVisible()
  await page.keyboard.press('Escape')
  await nav(page, '知识库')
  await page
    .locator('input[type=file]')
    .setInputFiles({
      name: 'guide.md',
      mimeType: 'text/markdown',
      buffer: Buffer.from('月光图书馆每周五下午三点开放，欢迎到访。'),
    })
  await expect(page.getByText('已建立索引，现在可以提问。')).toBeVisible()
  await expect(page.locator('.document-card')).toContainText('三点')
  await page.getByRole('button', { name: '删除 guide.md' }).click()
  await page.getByRole('button', { name: '确认删除' }).click()
  await expect(page.getByText('尚未接入资料')).toBeVisible()
})

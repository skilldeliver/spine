// Run against serve.py. No disk imports or remote requests.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const origin = 'http://127.0.0.1:' + (process.env.SPINE_PORT || '8791')

function file(record) {
  return {
    name: 'synthetic.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(record)),
  }
}

function study(orientation) {
  const image = {
    rows: 2,
    cols: 2,
    spacing: [1, 1],
    thickness: 1,
    orientation,
    center: 100,
    width: 200,
    pixels: Buffer.from([0, 0, 64, 0, 128, 0, 200, 0]).toString('base64'),
  }
  return file({ format: 'spine-local-v1', series: [{ title: 'Axial', images: [image, image] }] })
}

async function checkMeasurements(page) {
  await page.click('[data-id=compare]')
  await page.click('[data-id=measure]')
  const left = page.locator('.pane').first()
  const right = page.locator('.pane').last()
  const controls = (count) =>
    page.waitForFunction((n) => document.querySelectorAll('.clearLine:not([hidden])').length === n, count)
  const box = await left.locator('.scan').boundingBox()
  const x = box.x + box.width / 2
  const y = box.y + box.height / 2
  await page.mouse.move(x, y)
  await page.mouse.down()
  await controls(2)
  await page.mouse.move(x + 56, y + 32)
  // The second pane must paint the new endpoint while the drag is still active.
  await page.waitForFunction(() => {
    const canvas = document.querySelector('.pane:last-child .scan')
    const ctx = canvas.getContext('2d')
    const [r, g] = ctx.getImageData(canvas.width / 2 + 56, canvas.height / 2 + 32, 1, 1).data
    return g - r > 50
  })
  await page.mouse.up()
  await right.locator('.clearLine').click()
  await controls(0)
  await right.locator('.prev').click()
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x - 40, y)
  await page.mouse.up()
  await controls(1)
  assert.ok(await right.locator('.clearLine').isHidden())
  await right.locator('.next').click()
  await controls(2)
  await page.click('[data-id=reset]')
  await controls(0)
}

async function test(page) {
  const unexpected = []
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  await page.route('**/*', (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (
      url.origin !== origin ||
      req.method() !== 'GET' ||
      url.search ||
      !/^\/(?:[a-z-]+\.(?:css|js)|logo\.svg|fonts\/dm-sans\.woff2|api\/status)?$/.test(url.pathname)
    ) {
      unexpected.push(url.pathname)
      return route.abort()
    }
    return route.continue()
  })
  const $ = (s) => page.locator(s)
  const click = (s) => $(s).click()
  const open = () => click('.mast .open-file')
  const drawn = (selector) =>
    page.waitForFunction((s) => {
      const canvas = document.querySelector(s)
      if (!canvas || canvas.width < 5) return false
      const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data
      for (let i = 0; i < pixels.length; i += 4 * 43) if (pixels[i] > 45 && pixels[i + 3]) return true
      return false
    }, selector)
  await page.goto(origin)
  await drawn('.scan')
  assert.equal(await $('.seriesItem').count(), 3)
  const slider = $('.panes input[type=range]')
  const initial = await slider.inputValue()
  await click('.play')
  await page.waitForFunction((v) => document.querySelector('.panes input').value !== v, initial)
  await click('.play')
  await click('[data-id=compare]')
  assert.equal(await $('.scan').count(), 2)
  await click('[data-id=window]')
  assert.equal(await $('[data-id=window]').getAttribute('aria-pressed'), 'true')
  await click('.language')
  assert.equal(await $('html').getAttribute('lang'), 'de')
  await click('.language')
  await click('#tab-model')
  await drawn('.sr3d-stage canvas')
  const renderer = await $('.sr3d-stage canvas').getAttribute('data-renderer')
  assert.ok(['webgl2', 'cpu'].includes(renderer))
  if (process.env.SPINE_CPU) assert.equal(renderer, 'cpu')
  const discs = $('.sr3d-toggles button').nth(1)
  await discs.click()
  assert.equal(await discs.getAttribute('aria-pressed'), 'false')
  await click('.sr3d-save')
  await click('.sr3d-extras [type=submit]')
  assert.equal(await $('.sr3d-recall').count(), 1)
  await click('[data-page=opacity]')
  assert.equal(await $('.sr3d-ranges input').nth(1).isDisabled(), true)

  await open()
  await $('#file').setInputFiles(file({ format: 'unexpected' }))
  await $('.dialog-error').waitFor({ state: 'visible' })
  for (const orientation of [
    [0, 0, 0, 0, 0, 0],
    [1, 0, 0, 1, 0, 0],
    [1, 0, 0, 0, 0.9, 0],
  ]) {
    await click('dialog .cancel')
    await open()
    await $('#file').setInputFiles(study(orientation))
    await $('.dialog-error').waitFor({ state: 'visible' })
  }
  await $('#file').setInputFiles(study([0.707107, 0.707107, 0, -0.707107, 0.707107, 0]))
  await drawn('.scan')
  assert.equal(await $('#tab-model').count(), 0)
  assert.equal(await $('.study h1').innerText(), 'Local study')
  assert.equal(await $('.east').innerText(), 'LP')
  await checkMeasurements(page)
  await open()
  const triangle = {
    verts: Buffer.from(new Float32Array([-90, -90, 0, 90, -90, 0, 0, 90, 0]).buffer).toString('base64'),
    faces: Buffer.from(new Uint32Array([0, 1, 2]).buffer).toString('base64'),
  }
  const empty = { verts: '', faces: '' }
  await $('#file').setInputFiles(
    file({ format: 'spine-model-v1', layers: [triangle, empty, empty, empty] }),
  )
  await drawn('.sr3d-stage canvas')
  assert.equal(await $('#tab-images').count(), 0)
  assert.equal(await $('.sr3d-toggles button:visible').count(), 1)
  assert.equal(await $('.sr3d-recall').count(), 0)
  assert.equal(await $('.sr3d-label').isVisible(), false)
  await open()
  for (const parts of [[], [[11, 2]], [[0, 1]], [['C1', 1]]]) {
    await $('#file').setInputFiles(
      file({ format: 'spine-model-v1', layers: [{ ...triangle, parts }, empty, empty, empty] }),
    )
    await $('.dialog-error').waitFor({ state: 'visible' })
    await click('dialog .cancel')
    await open()
  }
  await $('#file').setInputFiles(
    file({
      format: 'spine-model-v1',
      layers: [{ ...triangle, parts: [[11, 1]] }, empty, empty, empty],
    }),
  )
  await drawn('.sr3d-stage canvas')
  const stage = await $('.sr3d-stage canvas').boundingBox()
  const [cx, cy] = [stage.x + stage.width / 2, stage.y + stage.height / 2]
  await page.mouse.move(cx, cy)
  await $('.sr3d-names output').waitFor({ state: 'visible' })
  assert.equal(await $('.sr3d-names output').innerText(), 'Vertebra C1')
  await page.mouse.move(stage.x + 5, stage.y + 5)
  await $('.sr3d-names output').waitFor({ state: 'hidden' })
  assert.equal(await $('.sr3d-names span:visible').count(), 0)
  await page.mouse.click(cx, cy)
  await $('.sr3d-names .selected').waitFor({ state: 'visible' })
  assert.equal(await $('.sr3d-names .selected').innerText(), 'C1')
  // The label sits beside the triangle, with its line ending on the surface.
  const tag = await $('.sr3d-names .selected').boundingBox()
  const dot = await $('.sr3d-names circle').boundingBox()
  assert.ok(tag.x > dot.x + dot.width && dot.x > stage.x)
  await page.mouse.click(cx, cy)
  await $('.sr3d-names .selected').waitFor({ state: 'hidden' })
  await click('.sr3d-label')
  await $('.sr3d-names span:visible').waitFor()
  await click('.sr3d-views button:nth-child(1)')
  assert.equal(await $('.sr3d-label').getAttribute('aria-pressed'), 'true')
  await open()
  await click('.demo-return')
  await drawn('.scan')
  assert.equal(await $('.seriesItem').count(), 3)
  await page.setViewportSize({ width: 390, height: 844 })
  for (const selector of ['#tab-images', '#tab-model']) {
    await click(selector)
    await drawn(selector === '#tab-images' ? '.scan' : '.sr3d-stage canvas')
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  }
  assert.deepEqual(errors, [])
  assert.deepEqual(unexpected, [])
  console.log('Passed with', renderer, 'including synthetic file imports and request checks.')
}

async function run() {
  const browser = await chromium.launch({
    executablePath: process.env.SPINE_BROWSER,
    args: process.env.SPINE_CPU ? ['--disable-webgl'] : [],
  })
  try {
    const page = await browser.newPage({
      viewport: { width: 1360, height: 840 },
      serviceWorkers: 'block',
    })
    page.setDefaultTimeout(10000)
    await test(page)
  } finally {
    await browser.close()
  }
}
run().catch((error) => {
  console.error(error)
  process.exitCode = 1
})

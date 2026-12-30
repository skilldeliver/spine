// Automatic mode against a stub of the local server. Every scan here is synthetic.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const { createServer } = require('node:http')
const { mkdirSync, readFileSync, existsSync } = require('node:fs')
const { extname, join } = require('node:path')

const port = Number(process.env.SPINE_PORT || 8802)
const origin = 'http://127.0.0.1:' + port
const web = join(process.env.SPINE_ROOT || join(__dirname, '..'), 'web')
const shots = process.env.SPINE_SHOTS
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }

const pixels = Buffer.alloc(32 * 32 * 2)
for (let i = 0; i < 1024; i++) pixels.writeUInt16LE((i % 32) * 6, 2 * i)
const slice = {
  rows: 32,
  cols: 32,
  spacing: [1, 1],
  thickness: 3,
  orientation: [0, 1, 0, 0, 0, -1],
  center: 100,
  width: 200,
  pixels: pixels.toString('base64'),
}
const images = {
  format: 'spine-local-v1',
  series: [
    { title: 'Sagittal', images: [slice, slice, slice] },
    { title: 'Axial', images: [slice, slice] },
  ],
}
const bytes = (array) => Buffer.from(array.buffer).toString('base64')
const layer = {
  verts: bytes(new Float32Array([-90, -90, 0, 90, -90, 0, 0, 90, 0])),
  faces: bytes(new Uint32Array([0, 1, 2])),
  parts: [[43, 1]],
}
const empty = { verts: '', faces: '' }
const model = { format: 'spine-model-v1', layers: [layer, empty, empty, empty] }

const found = [
  { id: 's1', study: 1, plane: 'Sagittal', weighting: 'T2', slices: 25, spacing: [0.7, 0.7, 3.3], suitable: true, reason: null },
  { id: 's2', study: 1, plane: 'Sagittal', weighting: 'T1', slices: 25, spacing: [0.8, 0.8, 3.3], suitable: true, reason: null },
  { id: 's3', study: 1, plane: 'Axial', weighting: 'T2', slices: 9, spacing: [0.6, 0.6, 3.3], suitable: false, reason: 'not_sagittal' },
]
const nasty = '<img src=x onerror=alert(1)>'
const tree = { '': ['clinic', nasty], clinic: ['disc one'], 'clinic/disc one': [], [nasty]: [] }
const ID = 'a'.repeat(16),
  OTHER = 'b'.repeat(16)

// The tests move this state forward by hand, so nothing depends on timing.
const server = { enabled: true, missing: [], job: null, results: [], posts: [], refused: null, polls: 0 }
const begin = (body) => ({
  state: 'running',
  path: body.path,
  step: 'find',
  progress: null,
  elapsed: 1,
  series: [],
  chosen: null,
  images: null,
  result: null,
  model: false,
  error: null,
})
const step = (changes) => Object.assign(server.job, { elapsed: server.job.elapsed + 1 }, changes)
const entry = (id, label, complete) => ({
  id,
  created: '2030-01-02T03:04:05Z',
  label,
  series: found,
  chosen: 's1',
  model: complete,
})
function complete(id = ID, label = 'disc one') {
  server.results = [entry(id, label, true), ...server.results.filter((r) => r.id !== id)]
  step({ state: 'done', step: 'surfaces', result: id, images: id, model: true })
}

function api(req, res, url, body) {
  const send = (status, value) => {
    res.writeHead(status, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify(value))
  }
  assert.equal(req.headers['x-spine'], '1')
  const route = req.method + ' ' + url.pathname.slice(5)
  if (route === 'GET status')
    return send(
      200,
      server.enabled
        ? { enabled: true, ready: !server.missing.length, missing: server.missing, job: server.job }
        : { enabled: false },
    )
  if (route === 'GET folders') {
    const path = url.searchParams.get('path')
    if (!(path in tree)) return send(404, { error: 'not_found' })
    const parent = path ? path.split('/').slice(0, -1).join('/') : null
    return send(200, { path, parent, folders: tree[path], files: tree[path].length ? 0 : 12 })
  }
  if (route === 'GET job') {
    server.polls++
    return send(200, { job: server.job })
  }
  if (route === 'POST jobs') {
    assert.equal(req.headers['content-type'], 'application/json')
    if (server.refused) return send(409, { error: server.refused })
    server.posts.push(JSON.parse(body))
    server.job = begin(server.posts.at(-1))
    return send(202, { job: server.job })
  }
  if (route === 'DELETE job') {
    step({ state: 'cancelled' })
    return send(200, { job: server.job })
  }
  if (route === 'GET results') return send(200, { results: server.results })
  const [, id, kind] = url.pathname.match(/^\/api\/results\/([0-9a-f]{16})\/(images|model)$/) || []
  if (id) return send(200, kind === 'images' ? images : model)
  send(404, { error: 'not_found' })
}

const http = createServer((req, res) => {
  const url = new URL(req.url, origin)
  if (url.pathname.startsWith('/api/')) {
    let body = ''
    req.on('data', (chunk) => (body += chunk))
    req.on('end', () => api(req, res, url, body))
    return
  }
  const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1)
  const path = join(web, name)
  if (!path.startsWith(web) || !existsSync(path)) return res.writeHead(404).end()
  res.writeHead(200, { 'Content-Type': types[extname(name)] || 'application/octet-stream' })
  res.end(readFileSync(path))
})

function reset(changes = {}) {
  Object.assign(server, { enabled: true, missing: [], job: null, results: [], posts: [], refused: null }, changes)
}

async function scenarios(browser) {
  const errors = []
  let page
  const $ = (s) => page.locator(s)
  const text = (s) => $(s).innerText()
  const visible = (s) => $(s).first().waitFor({ state: 'visible' })
  const gone = (s) => $(s).waitFor({ state: 'hidden' })
  const says = (part) => page.waitForFunction((p) => document.querySelector('#job p').textContent.includes(p), part)
  const shot = async (name) => shots && page.screenshot({ path: join(shots, name + '.png') })
  async function fresh(viewport = { width: 1280, height: 840 }) {
    await page?.context().close()
    page = await (await browser.newContext({ viewport, serviceWorkers: 'block' })).newPage()
    page.setDefaultTimeout(8000)
    page.on('pageerror', (e) => errors.push(e.message))
    page.on('dialog', (d) => errors.push('Unexpected dialog') && d.dismiss())
    await page.goto(origin)
    await visible('.mast')
  }
  const openScan = () => $('.mast .open-file').click()
  async function startJob() {
    await openScan()
    await $('.library-folders button', { hasText: 'clinic' }).first().click()
    await page.getByRole('button', { name: 'disc one' }).click()
    await page.waitForFunction(() => document.querySelector('.library-count').textContent.startsWith('12'))
    await $('.library-use').click()
    await gone('dialog')
    await visible('#job')
  }
  const selected = (id) => $(`#tab-${id}[aria-selected=true]`).waitFor()
  const local = () =>
    page.waitForFunction(() => document.querySelector('.study h1')?.textContent === 'Local study')
  const demo = async () => (await text('.study h1')) === 'Synthetic spine'

  // Without automatic mode, the original button and dialog stay in place.
  reset({ enabled: false })
  await fresh()
  assert.equal(await text('.mast .open-file'), 'Open file')
  assert.ok(await demo())
  assert.equal(await $('#job').isVisible(), false)
  await openScan()
  await visible('#file ~ .actions')
  assert.equal(await $('.library-folders').count(), 0)

  // Browse with untrusted names, start, then show the images before the model.
  reset()
  await fresh()
  assert.ok(await demo())
  assert.equal(await text('.mast .open-file'), 'Open scan')
  await openScan()
  await page.getByRole('button', { name: nasty }).waitFor()
  assert.equal(await $('dialog img').count(), 0)
  assert.equal(await $('.library-up').isDisabled(), true)
  await page.getByRole('button', { name: nasty }).click()
  await visible('.library-empty')
  await $('.library-up').click()
  await visible('.library-folders button')
  await shot('dialog')
  await $('dialog .cancel').click()
  await startJob()
  assert.deepEqual(server.posts, [{ path: 'clinic/disc one' }])
  await says('Step 1 of 5')
  step({ step: 'images', series: found, chosen: 's1' })
  step({ step: 'prepare', images: ID })
  await local()
  assert.equal(await $('.seriesItem').count(), 2)
  assert.equal(await $('#tab-model').count(), 0)
  await $('.seriesItem').nth(1).click()
  step({ step: 'segment', progress: 0.4, elapsed: 125 })
  await says('Step 4 of 5')
  await page.waitForFunction(() => document.querySelector('.job-time').textContent.startsWith('2:0'))
  await shot('progress')

  // A reload picks the job up again and still ends in the model.
  await page.reload()
  await says('Step 4 of 5')
  assert.equal(await text('.study h1'), 'Local study')
  await $('.seriesItem').nth(1).click()
  complete()
  await selected('model')
  await gone('#job')
  await $('.sr3d-label').click()
  await visible('.sr3d-names span:visible')
  assert.equal(await $('.sr3d-names span:visible').innerText(), 'L3')
  await shot('model')
  // The series chosen while waiting is still selected, and polling has stopped.
  await $('#tab-images').click()
  assert.equal(await $('.seriesItem').nth(1).getAttribute('aria-pressed'), 'true')
  const polls = server.polls
  await page.waitForTimeout(1500)
  assert.equal(server.polls, polls)

  // Another series replaces the model at the end without touching the view before that.
  await openScan()
  await visible('.library-recent button')
  assert.match(await text('.library-recent button'), /disc one[\s\S]*2030[\s\S]*3D model/)
  await $('.library-series summary').click()
  assert.equal(await $('.library-series button').count(), 1)
  await shot('series')
  await $('.library-series button').click()
  await gone('dialog')
  assert.deepEqual(server.posts.at(-1), { path: 'clinic/disc one', series: 's2' })
  step({ step: 'segment', series: found, chosen: 's2', images: OTHER })
  await says('Step 4 of 5')
  complete(OTHER)
  await selected('model')
  await gone('#job')

  // On load, the newest result opens instead of the demo.
  server.job = null
  await fresh()
  await selected('model')
  assert.equal(await $('#job').isVisible(), false)

  // A result waits behind a button when something else was opened meanwhile.
  reset()
  await fresh()
  await startJob()
  await openScan()
  assert.equal(await $('.library-use').isDisabled(), true)
  await visible('.library-note')
  await $('.library-file').click()
  await $('#file').setInputFiles({
    name: 'synthetic.json',
    mimeType: 'application/json',
    buffer: Buffer.from(JSON.stringify(model)),
  })
  await gone('dialog')
  step({ step: 'segment', series: found, chosen: 's1', images: ID })
  await says('Step 4 of 5')
  assert.equal(await $('#tab-images').count(), 0)
  complete()
  await says('ready')
  assert.equal(await $('#tab-images').count(), 0)
  await shot('ready')
  await $('.job-main').click()
  await visible('#tab-images')
  await selected('model')
  await gone('#job')

  // Cancel keeps the images and can start again. Closing the message survives a reload.
  reset()
  await fresh()
  await startJob()
  step({ step: 'segment', series: found, chosen: 's1', images: ID })
  await local()
  await $('.job-main').click()
  await says('Stopped')
  assert.equal(await text('.study h1'), 'Local study')
  await $('.job-main').click()
  await says('Step 1')
  assert.equal(server.posts.length, 2)
  await $('.job-main').click()
  await says('Stopped')
  await $('.job-close').click()
  await gone('#job')
  await page.reload()
  await visible('.mast')
  assert.equal(await $('#job').isVisible(), false)

  // Failures get a plain message each, and never an empty or raw one.
  const codes = ['no_dicom', 'no_images', 'weights', 'memory', 'segmentation', 'surfaces', 'limits', 'failed']
  const messages = new Set()
  for (const error of codes) {
    reset({ job: { ...begin({ path: 'clinic' }), state: 'failed', error } })
    await fresh()
    await visible('#job')
    const message = await text('#job p')
    assert.ok(message.length > 20 && !message.includes('_'), message)
    messages.add(message)
  }
  assert.equal(messages.size, codes.length)
  reset({ refused: 'busy' })
  await fresh()
  await openScan()
  await visible('.library-folders button')
  await $('.library-use').click()
  await visible('.dialog-error')
  assert.match(await text('.dialog-error'), /still being processed/)

  // Nothing suits 3D: say why and keep the images.
  for (const state of ['failed', 'done']) {
    reset()
    await fresh()
    await startJob()
    step({ step: 'prepare', series: [found[2]], images: ID, result: state === 'done' ? ID : null })
    await local()
    step({ state, error: state === 'failed' ? 'no_suitable_series' : null })
    await says('not taken from the side')
    assert.equal(await $('.seriesItem').count(), 2)
    assert.equal(await $('.job-main').isVisible(), false)
  }

  // A failure with an alternative leads straight to the other series.
  reset()
  await fresh()
  await startJob()
  step({ state: 'failed', error: 'segmentation', series: found, chosen: 's1', images: ID })
  await says('could not find the spine')
  await $('.job-main').click()
  await visible('.library-series button')
  await $('dialog .cancel').click()

  // Missing setup is explained. Images alone still work without the weights.
  reset({ missing: ['weights'] })
  await fresh()
  await openScan()
  await visible('.library-folders button')
  assert.match(await text('.library-note'), /model files are missing/)
  assert.equal(await $('.library-use').isDisabled(), false)
  reset({ missing: ['packages'] })
  await fresh()
  await openScan()
  await visible('.library-folders button')
  assert.equal(await $('.library-use').isDisabled(), true)

  // German, keyboard only, on a phone-sized screen.
  reset({ results: [entry(ID, 'disc one', true)] })
  await fresh({ width: 390, height: 844 })
  await $('.language').click()
  await $('.mast .open-file').focus()
  await page.keyboard.press('Enter')
  await page.getByRole('heading', { name: 'Aufnahme öffnen' }).waitFor()
  await visible('.library-recent button')
  await visible('.library-folders button')
  await shot('phone-dialog')
  await $('.library-folders button').first().focus()
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.activeElement.textContent === 'disc one')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.activeElement.matches('.library-use'))
  for (const button of await $('dialog button:visible').all())
    assert.ok((await button.boundingBox()).height >= 44)
  await page.keyboard.press('Enter')
  await says('Schritt 1 von 5')
  step({ step: 'segment', progress: 0.5 })
  await says('Schritt 4 von 5')
  await shot('phone-progress')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  const strip = await $('#job').boundingBox(),
    root = await $('#root').boundingBox()
  assert.ok(strip.y >= root.y + root.height - 1 && strip.y + strip.height <= 845)
  await $('.language').click()
  await says('Step 4 of 5')

  assert.deepEqual(errors, [])
  console.log('Passed automatic mode against the stub server.')
}

async function run() {
  if (shots) mkdirSync(shots, { recursive: true })
  await new Promise((resolve) => http.listen(port, '127.0.0.1', resolve))
  const browser = await chromium.launch({ executablePath: process.env.SPINE_BROWSER })
  try {
    await scenarios(browser)
  } finally {
    await browser.close()
    http.close()
  }
}
run().catch((error) => {
  console.error(error)
  process.exitCode = 1
})

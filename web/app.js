import { bindTabs, studyHeading } from './ui.js'
import { ic } from './icons.js'
import { Pane, defaultState, homeIndex, thumbnail } from './pane.js'
import { createModelSession, mountModel } from './model.js'

import { demoStudy } from './demo.js'
import { readLocal } from './import.js'
import { createLibrary } from './library.js'

const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)]
let modelSession
const root = $('#root'),
  dialog = $('#dialog')
let study,
  lang = 'en',
  tab = 'images',
  series,
  states,
  panes = [],
  active = 0,
  compare = false
let tool = 'scroll',
  order = false,
  cleanModel,
  collapsed = false
const t = (a, b) => (lang === 'en' ? a : b)
const current = () => panes[active],
  pause = () => panes.forEach((p) => p.stop())
const title = (s) =>
  lang === 'de'
    ? { Coronal: 'Koronar', Sagittal: 'Sagittal', Axial: 'Axial', Oblique: 'Schräg' }[s.title]
    : s.title
const studyName = () =>
  study.demo ? t('Synthetic spine', 'Synthetische Wirbelsäule') : t('Local study', 'Lokale Studie')
const names = () => ({
  images: t('Images', 'Bilder'),
  model: t('3D model', '3D-Modell'),
  scroll: t('Scroll', 'Blättern'),
  pan: t('Pan', 'Verschieben'),
  zoom: 'Zoom',
  window: t('Window', 'Fenster'),
  measure: t('Measure', 'Messen'),
  reset: t('Reset', 'Zurücksetzen'),
  compare: t('Compare', 'Vergleichen'),
  full: t('Full screen', 'Vollbild'),
  exit: t('Exit full screen', 'Vollbild beenden'),
  panel: t('Toggle series panel', 'Serienleiste umschalten'),
  help: t('Viewer guide', 'Kurzanleitung'),
})
const tip = () => ({
  scroll: t('Drag up or down to browse slices', 'Zum Blättern nach oben oder unten ziehen'),
  pan: t('Drag the image to move it', 'Zum Verschieben ziehen'),
  zoom: t('Drag up to zoom in, down to zoom out', 'Zum Vergrößern nach oben ziehen'),
  window: t(
    'Drag horizontally for width, vertically for level',
    'Horizontal für Breite, vertikal für Mitte ziehen',
  ),
  measure: t(
    'Drag between two points to estimate distance',
    'Für eine Schätzung zwischen zwei Punkten ziehen',
  ),
  reset: t(
    'Reset view and clear the current measurement',
    'Ansicht zurücksetzen und aktuelle Messung löschen',
  ),
  compare: t('Select a pane, then choose a series', 'Feld auswählen, dann Serie wählen'),
})
function btn(key, label = true, extra = '') {
  const name = names()[key],
    hint = tip()[key] || name
  return (
    '<button data-id="' +
    key +
    '" class="action ' +
    extra +
    '" aria-label="' +
    name +
    '" title="' +
    hint +
    '">' +
    ic(key, 18) +
    (label ? '<span>' + name + '</span>' : '') +
    '</button>'
  )
}
function openStudy(next, view) {
  pause()
  // A finished model joins images that are already open. Keep their state and measurements.
  const joined = study?.series.length && next.series === study.series
  study = next
  modelSession = createModelSession()
  if (joined) {
    tab = view || tab
    render()
    return
  }
  active = 0
  order = compare = collapsed = false
  tool = 'scroll'
  tab = view || (study.series.length ? 'images' : 'model')
  if (study.demo && location.hash === '#model') tab = 'model'
  series = (number) => study.series.find((s) => s.number === number)
  const [first, second = first] = study.series
  states = first ? [defaultState(first), defaultState(second)] : []
  render()
}
function render() {
  document.documentElement.lang = lang
  if (cleanModel) {
    cleanModel()
    cleanModel = null
  }
  panes.forEach((p) => p.destroy())
  panes = []
  const open = library.enabled ? library.title : t('Open file', 'Datei öffnen')
  const switchLanguage = t('Switch to German', 'Auf Englisch wechseln')
  root.dataset.view = tab
  root.innerHTML = `
    <header class="mast">
      <div class="brand"><img src="./logo.svg" alt="" width="36" height="36">Spine</div>
      <nav aria-label="${t('Study views', 'Ansichten')}">
        ${study.series.length ? btn('images') : ''}${study.model ? btn('model') : ''}
      </nav>
      <div class="utility">
        <button class="action language" title="${switchLanguage}" aria-label="${switchLanguage}">
          ${ic('lang')}${lang.toUpperCase()}
        </button>
        ${btn('help', false)}
        <button class="open-file" title="${open}" aria-label="${open}">
          ${ic('open')}<span>${open}</span>
        </button>
      </div>
    </header>
    <div id="view" role="tabpanel" aria-labelledby="tab-${tab}"></div>`
  bindTabs($('.mast nav'), tab, (id) => {
    tab = id
    render()
    $('#tab-' + tab).focus()
  })
  $('.language').onclick = () => {
    lang = t('de', 'en')
    render()
    $('.language').focus()
  }
  $('[data-id=help]').onclick = help
  $('.open-file').onclick = library.enabled ? library.openDialog : openDialog
  library.refresh()
  if (tab === 'images') viewer()
  if (tab === 'model') cleanModel = mountModel($('#view'), lang, modelSession, study)
}
function viewer() {
  const count = study.series.reduce((a, s) => a + s.images.length, 0)
  const detail =
    (study.demo ? t('Demo', 'Demo') : t('Local file', 'Lokale Datei')) +
    '<i>·</i>' +
    count +
    t(' images', ' Bilder')
  const side =
    '<aside class="series rail" id="seriesPanel">' +
    studyHeading(studyName(), detail, btn('panel', false)) +
    '<div class="listTitle"><strong>' +
    t('Series', 'Serien') +
    ' <span>' +
    study.series.length +
    '</span></strong><button class="sort" title="' +
    t('Change series order', 'Sortierung ändern') +
    '">' +
    ic('sort', 16) +
    '<span></span></button></div>' +
    '<div class="seriesList"></div>' +
    '<p class="demo-caption"><strong>' +
    (study.demo ? t('Synthetic demo', 'Synthetische Demo') : t('Local file', 'Lokale Datei')) +
    '</strong>' +
    (study.demo
      ? t(
          'These slices are generated from geometry. No patient images are included.',
          'Diese Schnitte entstehen aus geometrischen Formen. Sie enthalten keine Patientenbilder.',
        )
      : t(
          'Close this tab when finished. Do not share files containing medical data.',
          'Schließen Sie danach den Tab. Teilen Sie keine medizinischen Daten.',
        )) +
    '</p></aside>'
  const bar =
    '<div class="tools">' +
    btn('panel', false, 'showPanel') +
    '<div class="mode segments">' +
    ['scroll', 'pan', 'zoom', 'window', 'measure'].map((k) => btn(k)).join('') +
    '</div>' +
    '<i class="vsep"></i>' +
    btn('reset', false) +
    '<div class="end">' +
    btn('compare') +
    '<i class="vsep"></i>' +
    btn('full', false) +
    '</div></div>'
  $('#view').innerHTML =
    '<div id="reader" class="' +
    (collapsed ? 'collapsed' : '') +
    '">' +
    side +
    '<button class="scrim" tabindex="-1" aria-label="' +
    t('Close panel', 'Schließen') +
    '"></button>' +
    '<section class="workstation stage">' +
    bar +
    '<div class="panes"></div>' +
    '<footer class="info"><span class="hint"></span><span class="notice">' +
    ic('info', 16) +
    t('Not for diagnosis', 'Nicht zur Diagnose') +
    '</span></footer></section></div>'
  const reader = $('#reader')
  const show = $('.showPanel')
  const hide = $('.series [data-id=panel]')
  for (const button of [show, hide]) {
    button.setAttribute('aria-controls', 'seriesPanel')
    button.setAttribute('aria-expanded', String(button === hide))
  }
  function togglePanel() {
    if (
      reader.classList.contains('drawer') ||
      document.fullscreenElement ||
      reader.classList.contains('expanded') ||
      matchMedia('(max-width: 760px), (max-height: 540px)').matches
    ) {
      reader.classList.toggle('drawer')
    } else {
      collapsed = !collapsed
      reader.classList.toggle('collapsed', collapsed)
    }
    $('.workstation').inert = reader.classList.contains('drawer')
    const visible = $('.series').getClientRects().length > 0
    const target = visible ? hide : show
    target.focus()
  }
  $$('#reader [data-id=panel],.scrim').forEach((el) => (el.onclick = togglePanel))
  $('.sort').onclick = () => {
    order = !order
    renderList()
  }
  renderList()
  for (const b of $$('.mode button')) b.onclick = () => chooseTool(b.dataset.id)
  $('[data-id=reset]').onclick = () => {
    current().reset()
    chooseTool('scroll')
  }
  $('[data-id=compare]').onclick = () => {
    if (compare && active === 1) states.reverse()
    if (!compare && states[0].series.number === states[1].series.number)
      states[1] = defaultState(study.series.find((s) => s !== states[0].series) || states[0].series)
    compare = !compare
    active = 0
    renderPanes()
  }
  $('[data-id=full]').onclick = fullScreen
  renderPanes()
}
function renderList() {
  const list = $('.seriesList')
  $('.sort span').textContent = order ? t('By plane', 'Ebene') : t('By number', 'Nummer')
  const item = (n) => {
    const s = series(n)
    return (
      '<button class="seriesItem" data-series="' +
      n +
      '"><canvas class="preview" width="216" height="192" aria-hidden="true"></canvas>' +
      '<span class="seriesText"><b>' +
      title(s) +
      '</b><small>' +
      t('Series ', 'Serie ') +
      n +
      '<i>·</i>' +
      s.images.length +
      t(' images', ' Bilder') +
      '</small></span></button>'
    )
  }
  const groups = study.series.slice()
  if (order) groups.sort((a, b) => title(a).localeCompare(title(b)))
  list.innerHTML = groups.map((s) => item(s.number)).join('')
  for (const b of $$('.seriesItem')) {
    const s = series(+b.dataset.series)
    b.title = s.description
    thumbnail(b.querySelector('canvas'), s.images[homeIndex(s)])
    b.onclick = () => {
      if (current().state.series !== s) current().choose(s)
      if ($('#reader').classList.contains('drawer')) {
        $('.scrim').click()
      }
      updateActive()
    }
  }
  if (panes.length) updateActive()
}
function renderPanes() {
  panes.forEach((p) => p.destroy())
  panes = []
  const grid = $('.panes')
  grid.classList.toggle('dual', compare)
  grid.innerHTML = ''
  $('[data-id=compare]').setAttribute('aria-pressed', String(compare))
  for (let i = 0; i < 1 + Number(compare); i++) {
    const el = document.createElement('section')
    el.className = 'pane'
    grid.appendChild(el)
    panes.push(
      new Pane(el, states[i], {
        title,
        t,
        pause,
        measurementChanged: (image) => {
          for (const pane of panes) {
            if (pane.image === image) pane.requestDraw()
          }
        },
        tool: () => tool,
        activate: (p) => {
          if (p !== current()) {
            active = panes.indexOf(p)
            updateActive()
          }
        },
      }),
    )
  }
  chooseTool(tool)
  updateActive()
}
function updateActive() {
  panes.forEach((p, i) => p.el.classList.toggle('active', i === active))
  for (const b of $$('.seriesItem')) {
    const selected = +b.dataset.series === states[active].series.number
    b.setAttribute('aria-pressed', String(selected))
    b.classList.toggle(
      'other',
      compare && !selected && +b.dataset.series === states[1 - active].series.number,
    )
  }
}
function chooseTool(name) {
  tool = name
  for (const b of $$('.mode button')) b.setAttribute('aria-pressed', String(b.dataset.id === name))
  $('.panes').dataset.tool = name
  $('.hint').innerHTML =
    ic(tool, 16) +
    (compare && tool === 'scroll'
      ? tip().compare
      : tool === 'scroll'
        ? matchMedia('(pointer:coarse)').matches
          ? t('Swipe up or down for slices', 'Zum Blättern wischen')
          : t('Scroll or use ↑ ↓ to browse slices', 'Mit Mausrad oder ↑ ↓ blättern')
        : tip()[tool])
}
async function fullScreen() {
  const el = $('#reader')
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else if (el.classList.contains('expanded')) el.classList.remove('expanded')
    else await el.requestFullscreen()
  } catch {
    el.classList.toggle('expanded')
  }
  syncFull()
}
function syncFull() {
  const b = $('[data-id=full]')
  if (!b) return
  if ($('#reader').classList.contains('drawer')) $('.scrim').click()
  const k = document.fullscreenElement || $('#reader').classList.contains('expanded') ? 'exit' : 'full'
  b.innerHTML = ic(k)
  b.title = names()[k]
  b.setAttribute('aria-label', b.title)
}
document.addEventListener('fullscreenchange', syncFull)
function showDialog(title, html) {
  pause()
  if (dialog.open) dialog.close()
  dialog.innerHTML =
    '<div class="modalTitle"><h2 id="modalTitle">' +
    title +
    '</h2><button class="ctl cancel" aria-label="' +
    t('Close', 'Schließen') +
    '">' +
    ic('close') +
    '</button></div>' +
    html
  dialog.setAttribute('aria-labelledby', 'modalTitle')
  for (const b of $$('.cancel')) b.onclick = () => dialog.close()
  dialog.onclick = (e) => {
    const r = dialog.getBoundingClientRect()
    if (
      e.target === dialog &&
      (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
    )
      dialog.close()
  }
  dialog.showModal()
}
function openDialog() {
  showDialog(
    t('Open a local file', 'Lokale Datei öffnen'),
    `<p>${t('Select a Spine JSON file created with the local conversion tools. The file stays in this tab. Opening a file replaces the current view and clears saved views.', 'Wählen Sie eine lokal konvertierte Spine-JSON-Datei. Sie bleibt in diesem Tab. Beim Öffnen werden die aktuelle Ansicht und gespeicherte Ansichten ersetzt.')}</p>
    <input type="file" id="file" accept=".json" hidden>
    <p class="dialog-error" role="alert" hidden></p>
    <div class="actions">
      ${study.demo ? '' : `<button class="demo-return">${t('Return to demo', 'Zurück zur Demo')}</button>`}
      <button class="open-file">${t('Choose file', 'Datei auswählen')}</button>
    </div>`,
  )
  const file = $('#file'),
    button = $('.actions .open-file'),
    error = $('.dialog-error')
  button.onclick = () => file.click()
  if (!study.demo)
    $('.demo-return').onclick = () => {
      dialog.close()
      openStudy(demoStudy())
    }
  file.onchange = async () => {
    const selection = file.files[0]
    file.value = ''
    if (!selection) return
    error.hidden = true
    button.disabled = true
    try {
      const next = await readLocal(selection)
      if (!file.isConnected || !dialog.open) return
      dialog.close()
      openStudy(next)
    } catch {
      error.textContent = t(
        'Unsupported or damaged file. Use a valid Spine export under 180 MiB.',
        'Datei nicht unterstützt oder beschädigt. Wählen Sie einen Spine-Export unter 180 MiB.',
      )
      error.hidden = false
    } finally {
      button.disabled = false
    }
  }
}

function help() {
  const rows = [
    ['↑ ↓', t('Step through slices or use the mouse wheel', 'Mit Pfeiltasten oder Mausrad blättern')],
    ['Space', t('Play or pause the series', 'Wiedergabe starten oder pausieren')],
    ['+ / −', t('Zoom in or out, or pinch with two fingers', 'Zoomen, auch mit zwei Fingern')],
    ['S P Z', t('Scroll, pan, zoom', 'Blättern, verschieben, zoomen')],
    [
      'W',
      t(
        'Drag horizontally for width, vertically for level',
        'Horizontal für Breite, vertikal für Mitte ziehen',
      ),
    ],
    [
      'M',
      t('Measure one line per image, in millimetres', 'Eine Strecke pro Bild in Millimetern messen'),
    ],
    ['C', tip().compare],
    ['R', tip().reset],
    ['F', names().full],
  ]
  if (tab === 'model') {
    showDialog(
      names().help,
      '<p>' +
        t(
          'Drag to rotate, Shift + drag to pan, and scroll to zoom. Use the arrow keys to rotate and Home to reset. Saved views last until you reload or open another file.',
          'Ziehen zum Drehen, Umschalt + Ziehen zum Verschieben und Scrollen zum Zoomen. Pfeiltasten drehen, Pos1 setzt die Ansicht zurück. Gespeicherte Ansichten gelten bis zum Neuladen oder Dateiwechsel.',
        ) +
        '</p>',
    )
    return
  }
  showDialog(
    names().help,
    '<div class="keys">' +
      rows.map(([k, d]) => '<div><kbd>' + k + '</kbd><span>' + d + '</span></div>').join('') +
      '</div>' +
      '<p>' +
      t(
        'Series are grouped by plane. Edge letters follow each image’s orientation. Zoom is relative to the fitted view.',
        'Die Serien sind nach Ebene gruppiert. Die Buchstaben am Rand folgen der Bildorientierung. Der Zoom bezieht sich auf die eingepasste Ansicht.',
      ) +
      '</p>' +
      '<p>' +
      t(
        'Measurements are temporary estimates. For diagnosis, use the original DICOM study in the clinic’s validated software.',
        'Messungen sind vorläufige Schätzungen. Zur Befundung die DICOM-Originale in der validierten Kliniksoftware verwenden.',
      ) +
      '</p>',
  )
}
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || tab !== 'images' || dialog.open || !current()) return
  if (e.key === 'Escape') {
    const reader = $('#reader')
    if (reader.classList.contains('drawer')) {
      $('.scrim').click()
    } else reader.classList.remove('expanded')
    syncFull()
    return
  }
  if ($('#reader').classList.contains('drawer')) return
  if (
    e.target.matches('input') &&
    ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)
  )
    return
  if (e.target.closest('button,a') && (e.key === ' ' || e.key === 'Enter')) return
  const p = current(),
    k = e.key.toLowerCase(),
    shortcut = { s: 'scroll', p: 'pan', z: 'zoom', w: 'window', m: 'measure' }[k]
  if (shortcut) chooseTool(shortcut)
  else if (['arrowup', 'arrowleft', 'arrowdown', 'arrowright'].includes(k)) {
    p.stop()
    p.step(k === 'arrowup' || k === 'arrowleft' ? -1 : 1)
  } else if (['=', '+', '-'].includes(k)) p.setZoom(p.state.zoom * (k === '-' ? 1 / 1.2 : 1.2))
  else if (k === ' ') p.toggle()
  else if (k === 'r') $('[data-id=reset]').click()
  else if (k === 'c') $('[data-id=compare]').click()
  else if (k === 'f') fullScreen()
  else if (k === '?' && !document.fullscreenElement) help()
  else return
  e.preventDefault()
})
document.addEventListener('visibilitychange', () => {
  if (document.hidden) pause()
})
// Without automatic mode on the server, everything below comes down to opening the demo.
const library = createLibrary({
  strip: $('#job'),
  dialog,
  language: () => lang,
  currentStudy: () => study,
  openStudy,
  showDialog,
  openFile: openDialog,
})
if (!(await library.connect())) openStudy(demoStudy())
library.resume()

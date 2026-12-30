import { ic } from './icons.js'
import { readLocal } from './import.js'

// Automatic mode. The local server finds suitable series and builds the 3D model.
// Folder and scan names come from disk, so they only ever reach the page as textContent.
const steps = ['find', 'images', 'prepare', 'segment', 'surfaces']

const labels = {
  en: {
    title: 'Open scan',
    intro:
      'Choose the folder with your MRI scan. Spine finds the right images and builds the 3D model on this computer.',
    recent: 'Recent scans',
    withModel: '3D model',
    imagesOnly: 'Images only',
    choose: 'Choose a folder',
    root: 'Data folder',
    up: 'Up one level',
    use: 'Use this folder',
    empty: 'No folders in here',
    files: (n) => (n === 1 ? '1 file here' : n + ' files here') + '. Subfolders are included.',
    file: 'Open a Spine file',
    another: 'Build the 3D model from another series',
    loading: 'Opening…',
    busy: 'Another scan is still being processed. Wait for it to finish or cancel it first.',
    weights: 'The AI model files are missing, so only the images can be shown. See the setup guide.',
    packages: 'Automatic 3D models are not set up on this computer yet. See the setup guide.',
    step: (n) => `Step ${n} of ${steps.length}`,
    steps: {
      find: 'Looking for MRI images',
      images: 'Preparing the images',
      prepare: 'Preparing the scan for 3D',
      segment: 'Finding vertebrae and discs. This takes a few minutes.',
      surfaces: 'Building the 3D model',
    },
    starting: 'Starting',
    cancel: 'Cancel',
    close: 'Close',
    ready: 'Your 3D model is ready.',
    imagesReady: 'Your images are ready.',
    show: 'Show result',
    again: 'Try again',
    other: 'Choose another series',
    cancelled: 'Stopped.',
    lost: 'No answer from Spine. Check that it is still running.',
    planes: { Sagittal: 'Sagittal', Axial: 'Axial', Coronal: 'Coronal', Oblique: 'Oblique' },
    slices: (n) => (n === 1 ? '1 slice' : n + ' slices'),
    apart: (mm) => mm + ' mm apart',
    used: 'Used now',
    none: 'None of these images suit a 3D model: ',
    reasons: {
      compressed: 'compressed files',
      too_few_slices: 'too few slices',
      not_sagittal: 'not taken from the side',
      irregular: 'uneven slices',
      unsupported: 'unsupported format',
    },
    errors: {
      no_dicom: 'No MRI images in this folder. Try the folder above it or another one.',
      no_images: 'The MRI images in this folder cannot be read.',
      no_suitable_series: 'None of these images suit a 3D model.',
      weights: 'The AI model files are missing. See the setup guide.',
      memory: 'Not enough memory for the 3D model. Close other programs and try again.',
      segmentation: 'The AI could not find the spine in this scan.',
      surfaces: 'The 3D model could not be built from this scan.',
      limits: 'This folder holds too much. Choose one with a single scan.',
      not_found: 'This folder or scan is no longer there.',
      busy: 'Another scan is still being processed.',
      open: 'The result could not be opened.',
      failed: 'Something went wrong while processing this scan.',
    },
  },
  de: {
    title: 'Aufnahme öffnen',
    intro:
      'Wählen Sie den Ordner mit Ihren MRT-Bildern. Spine findet die passenden Bilder und erstellt das 3D-Modell auf diesem Computer.',
    recent: 'Letzte Aufnahmen',
    withModel: '3D-Modell',
    imagesOnly: 'Nur Bilder',
    choose: 'Ordner auswählen',
    root: 'Datenordner',
    up: 'Eine Ebene höher',
    use: 'Diesen Ordner verwenden',
    empty: 'Keine Unterordner',
    files: (n) => (n === 1 ? '1 Datei hier' : n + ' Dateien hier') + '. Unterordner zählen mit.',
    file: 'Spine-Datei öffnen',
    another: '3D-Modell aus einer anderen Serie erstellen',
    loading: 'Wird geöffnet…',
    busy: 'Eine andere Aufnahme wird noch verarbeitet. Bitte warten oder zuerst abbrechen.',
    weights: 'Die KI-Modelldateien fehlen. Es können nur Bilder gezeigt werden. Siehe Anleitung.',
    packages: 'Automatische 3D-Modelle sind hier noch nicht eingerichtet. Siehe Anleitung.',
    step: (n) => `Schritt ${n} von ${steps.length}`,
    steps: {
      find: 'MRT-Bilder werden gesucht',
      images: 'Bilder werden vorbereitet',
      prepare: 'Aufnahme wird für 3D vorbereitet',
      segment: 'Wirbel und Bandscheiben werden erkannt. Das dauert einige Minuten.',
      surfaces: '3D-Modell wird erstellt',
    },
    starting: 'Wird gestartet',
    cancel: 'Abbrechen',
    close: 'Schließen',
    ready: 'Ihr 3D-Modell ist fertig.',
    imagesReady: 'Ihre Bilder sind fertig.',
    show: 'Ergebnis zeigen',
    again: 'Erneut versuchen',
    other: 'Andere Serie wählen',
    cancelled: 'Abgebrochen.',
    lost: 'Spine antwortet nicht. Prüfen Sie, ob es noch läuft.',
    planes: { Sagittal: 'Sagittal', Axial: 'Axial', Coronal: 'Koronar', Oblique: 'Schräg' },
    slices: (n) => (n === 1 ? '1 Schicht' : n + ' Schichten'),
    apart: (mm) => mm + ' mm Abstand',
    used: 'Aktuell verwendet',
    none: 'Keine dieser Aufnahmen eignet sich für ein 3D-Modell: ',
    reasons: {
      compressed: 'komprimierte Dateien',
      too_few_slices: 'zu wenige Schichten',
      not_sagittal: 'nicht von der Seite aufgenommen',
      irregular: 'ungleichmäßige Schichten',
      unsupported: 'nicht unterstütztes Format',
    },
    errors: {
      no_dicom: 'Keine MRT-Bilder in diesem Ordner. Versuchen Sie einen anderen.',
      no_images: 'Die MRT-Bilder in diesem Ordner sind nicht lesbar.',
      no_suitable_series: 'Keine dieser Aufnahmen eignet sich für ein 3D-Modell.',
      weights: 'Die KI-Modelldateien fehlen. Siehe Anleitung.',
      memory: 'Zu wenig Arbeitsspeicher. Schließen Sie andere Programme und versuchen Sie es erneut.',
      segmentation: 'Die KI konnte die Wirbelsäule nicht erkennen.',
      surfaces: 'Aus dieser Aufnahme konnte kein 3D-Modell erstellt werden.',
      limits: 'Dieser Ordner enthält zu viel. Wählen Sie einen mit nur einer Aufnahme.',
      not_found: 'Dieser Ordner oder diese Aufnahme ist nicht mehr vorhanden.',
      busy: 'Eine andere Aufnahme wird noch verarbeitet.',
      open: 'Das Ergebnis konnte nicht geöffnet werden.',
      failed: 'Bei der Verarbeitung ist ein Fehler aufgetreten.',
    },
  },
}

async function request(method, path, body) {
  const headers = { 'X-Spine': '1' }
  if (body) headers['Content-Type'] = 'application/json'
  const response = await fetch('/api/' + path, {
    method,
    headers,
    body: body && JSON.stringify(body),
    cache: 'no-store',
  })
  if (response.ok) return response
  const { error } = await response.json().catch(() => ({}))
  throw Object.assign(new Error('Request refused'), { code: error || 'failed' })
}
const json = async (...args) => (await request(...args)).json()

// Results pass the same checks as a file that the user picks.
async function fetchStudy(id, kind) {
  const study = await readLocal(await (await request('GET', `results/${id}/${kind}`)).blob())
  if (kind === 'images' ? !study.series.length : !study.model) throw new Error('Unsupported file')
  return study
}

function node(tag, className, text) {
  const el = document.createElement(tag)
  if (className) el.className = className
  if (text !== undefined) el.textContent = text
  if (tag === 'button') el.type = 'button'
  return el
}

export function createLibrary({ strip, language, currentStudy, openStudy, showDialog, dialog, openFile }) {
  const text = () => labels[language()] || labels.en
  let enabled = false,
    missing = [],
    job = null,
    lost = false,
    folder = ''
  // A result replaces the view only while the user still looks at what was open when the
  // job began, or at the images that the same job delivered.
  let baseline = null,
    shown = null,
    offer = null,
    openError = false,
    timer

  const running = () => job?.state === 'running'
  function errorText(code) {
    const t = text()
    if (code === 'packages') return t.packages
    return t.errors[code === 'path' ? 'not_found' : code] || t.errors.failed
  }

  function describe({ plane, weighting, slices, spacing }) {
    const t = text()
    const gap = Number.isFinite(spacing?.[2]) ? t.apart(Math.round(spacing[2] * 10) / 10) : null
    return [t.planes[plane], weighting, t.slices(slices), gap].filter(Boolean).join(' · ')
  }

  async function open(id, model) {
    const have = shown?.id === id && currentStudy() === shown.study ? shown.study : null
    if (have && (!model || have.model)) return
    const [images, mesh] = await Promise.all([
      have || fetchStudy(id, 'images'),
      model ? fetchStudy(id, 'model') : null,
    ])
    const study = { demo: false, series: images.series, model: mesh?.model ?? null }
    openStudy(study, model ? 'model' : 'images')
    baseline = study
    shown = { id, study }
  }

  function outcome() {
    const t = text()
    if (openError) return { message: t.errors.open }
    if (lost) return { message: t.lost }
    if (offer) return { message: offer.model ? t.ready : t.imagesReady, action: 'show' }
    if (!job || running()) return null
    const alternatives = job.series?.some((s) => s.suitable && s.id !== job.chosen)
    if (job.state === 'cancelled') return { message: t.cancelled, action: 'again' }
    if (job.error === 'no_suitable_series' || (job.state === 'done' && !job.model)) {
      const reasons = [...new Set(job.series?.map((s) => t.reasons[s.reason]).filter(Boolean))]
      return { message: reasons.length ? t.none + reasons.join(', ') + '.' : t.errors.no_suitable_series }
    }
    if (job.state === 'failed')
      return {
        message: errorText(job.error),
        action: job.error === 'no_dicom' ? 'open' : alternatives ? 'other' : 'again',
      }
    return null
  }

  // Remember a closed message across a reload without storing any folder name.
  const mark = () => `${job?.state}:${job?.error}:${job?.elapsed}`
  function dismiss() {
    if (job && !running()) sessionStorage.setItem('spine-dismissed', mark())
    offer = null
    openError = lost = false
    if (!running()) job = job && { ...job, dismissed: true }
    refresh()
  }

  // Update in place: the step is a live region and must not repeat itself every second.
  strip.innerHTML = `<div class="job-text"><p role="status"></p><span class="job-time"></span></div>
    <div class="job-steps" aria-hidden="true">${steps.map(() => '<i><b></b></i>').join('')}</div>
    <div class="job-actions"><button type="button" class="job-main"></button>
    <button type="button" class="ctl job-close">${ic('close')}</button></div>`
  const status = strip.querySelector('[role=status]'),
    time = strip.querySelector('.job-time'),
    bars = [...strip.querySelectorAll('.job-steps i')],
    main = strip.querySelector('.job-main'),
    close = strip.querySelector('.job-close')
  close.onclick = dismiss

  const put = (el, value) => {
    if (el.textContent !== value) el.textContent = value
  }

  function refresh() {
    const t = text()
    const active = running() && !lost && !openError
    const result = active || job?.dismissed ? null : outcome()
    const alert = active || !result ? null : result
    strip.hidden = !active && !alert
    if (strip.hidden) return
    strip.dataset.state = active ? 'running' : offer ? 'ready' : 'message'
    const index = steps.indexOf(job?.step)
    put(
      status,
      active ? (index < 0 ? t.starting : `${t.step(index + 1)}: ${t.steps[job.step]}`) : alert.message,
    )
    const seconds = Math.max(0, Math.floor(job?.elapsed || 0))
    put(time, active ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}` : '')
    bars.forEach((bar, i) => {
      const known = i === index && Number.isFinite(job?.progress)
      bar.className = i < index ? 'done' : i === index ? (known ? 'now known' : 'now') : ''
      bar.firstChild.style.width = known ? Math.min(1, Math.max(0, job.progress)) * 100 + '%' : ''
    })
    const action = active ? 'cancel' : alert.action
    main.hidden = !action
    if (action) put(main, { ...t, open: t.title }[action])
    main.onclick = () => actions[action]()
    close.hidden = active
    close.title = t.close
    close.setAttribute('aria-label', t.close)
  }

  const actions = {
    async cancel() {
      main.disabled = true
      try {
        follow((await json('DELETE', 'job')).job)
      } catch {
        // The next poll shows the actual state.
      } finally {
        main.disabled = false
      }
    },
    async show() {
      main.disabled = true
      const { id, model } = offer
      try {
        await open(id, model)
        offer = null
        job = job && { ...job, dismissed: job.model }
      } catch {
        offer = null
        openError = true
      } finally {
        main.disabled = false
        refresh()
      }
    },
    async again() {
      try {
        await start(job.path, job.chosenByUser)
      } catch (error) {
        job = { ...job, state: 'failed', error: error.code || 'failed' }
        refresh()
      }
    },
    other: () => openDialog(true),
    open: () => openDialog(),
  }

  async function start(path, series) {
    const { job: next } = await json('POST', 'jobs', series ? { path, series } : { path })
    sessionStorage.removeItem('spine-dismissed')
    baseline = currentStudy()
    offer = null
    openError = false
    follow({ ...next, chosenByUser: series })
  }

  function follow(next) {
    clearTimeout(timer)
    job = next && { ...next, chosenByUser: next.chosenByUser ?? job?.chosenByUser }
    lost = false
    refresh()
    if (running()) timer = setTimeout(poll, 1000)
    else if (job) finish()
  }

  async function poll() {
    let next
    try {
      next = (await json('GET', 'job')).job
    } catch {
      lost = true
      refresh()
      timer = setTimeout(poll, 3000)
      return
    }
    // The server restarted and no longer knows this job.
    if (!next) next = { ...job, state: 'failed', error: 'failed' }
    // Another series of the same scan has the same images, so leave the view alone until the end.
    const early = next.state === 'running' && next.images && !job.chosenByUser
    if (early && shown?.id !== next.images && undisturbed()) {
      try {
        await open(next.images, false)
      } catch {
        // The combined result reports a problem at the end.
      }
    }
    follow(next)
  }

  const undisturbed = () => currentStudy() === baseline && !dialog.open

  async function finish() {
    const id = job.result || job.images
    if (!id || (job.state !== 'done' && (shown?.id === id || job.chosenByUser))) return
    const model = job.state === 'done' && job.model
    if (!undisturbed()) {
      offer = { id, model }
      refresh()
      return
    }
    try {
      await open(id, model)
    } catch {
      openError = true
    }
    refresh()
  }

  // Resolve to true when a finished scan was opened in place of the demo.
  async function connect() {
    let info
    try {
      info = await json('GET', 'status')
    } catch {
      return false
    }
    if (info.enabled !== true) return false
    enabled = true
    missing = info.missing || []
    try {
      const { results } = await json('GET', 'results')
      const latest = info.job?.images
        ? { id: info.job.images, model: info.job.state === 'done' && info.job.model }
        : results[0]
      if (latest) await open(latest.id, latest.model)
    } catch {
      openError = true
    }
    job = info.job
    return Boolean(shown)
  }

  // Call once a study is on screen, so an unfinished job knows what it may replace.
  function resume() {
    baseline = currentStudy()
    if (running()) follow(job)
    else if (job && sessionStorage.getItem('spine-dismissed') === mark()) job.dismissed = true
    refresh()
  }

  async function openDialog(showSeries = false) {
    const t = text()
    showDialog(
      t.title,
      `<p>${t.intro}</p>
      <p class="library-note" hidden></p>
      <section class="library-recent" hidden><h3>${t.recent}</h3><div class="library-list"></div></section>
      <section>
        <h3 id="library-choose">${t.choose}</h3>
        <div class="library-path"><button type="button" class="ctl library-up" title="${t.up}" aria-label="${t.up}">${ic('left')}</button><span></span></div>
        <div class="library-list library-folders" role="group" aria-labelledby="library-choose"></div>
        <p class="library-count" role="status"></p>
      </section>
      <details class="library-series" hidden><summary>${t.another}</summary><div></div></details>
      <p class="dialog-error" role="alert" hidden></p>
      <div class="actions">
        <button type="button" class="library-file">${t.file}</button>
        <button type="button" class="open-file library-use">${t.use}</button>
      </div>`,
    )
    dialog.classList.add('library')
    dialog.addEventListener('close', () => dialog.classList.remove('library'), { once: true })
    const q = (s) => dialog.querySelector(s)
    const use = q('.library-use'),
      up = q('.library-up'),
      list = q('.library-folders'),
      error = q('.dialog-error'),
      note = q('.library-note')
    let view = null,
      latest = 0
    const alive = () => dialog.open && use.isConnected
    const blocked = running() || missing.includes('packages')
    note.textContent = running()
      ? t.busy
      : missing.includes('packages')
        ? t.packages
        : missing.includes('weights')
          ? t.weights
          : ''
    note.hidden = !note.textContent
    use.disabled = true
    const fail = (problem) => {
      if (!alive()) return
      error.textContent = errorText(problem.code || 'open')
      error.hidden = false
    }
    async function attempt(button, task) {
      error.hidden = true
      button.disabled = true
      try {
        await task()
        if (alive()) dialog.close()
      } catch (problem) {
        fail(problem)
      } finally {
        button.disabled = false
      }
    }

    function drawFolder(moveFocus) {
      q('.library-path span').textContent = view.path ? view.path.split('/').join(' / ') : t.root
      up.disabled = view.parent === null
      list.replaceChildren(
        ...view.folders.map((name) => {
          const button = node('button', 'library-item')
          button.innerHTML = ic('open')
          button.append(node('span', '', name))
          button.onclick = () => browse(view.path ? view.path + '/' + name : name, true)
          return button
        }),
      )
      if (!view.folders.length) list.append(node('p', 'library-empty', t.empty))
      list.scrollTop = 0
      q('.library-count').textContent = t.files(view.files)
      use.disabled = blocked
      if (moveFocus) (list.querySelector('button') || (use.disabled ? up : use)).focus()
    }
    async function browse(path, moveFocus) {
      const turn = ++latest
      error.hidden = true
      try {
        const next = await json('GET', 'folders?path=' + encodeURIComponent(path))
        if (turn !== latest || !alive()) return
        view = next
        folder = view.path
        drawFolder(moveFocus)
      } catch (problem) {
        // A remembered folder can disappear between visits.
        if (path && !view) browse('', moveFocus)
        else fail(problem)
      }
    }
    up.onclick = () => browse(view.parent, true)
    use.onclick = () => attempt(use, () => start(view.path))
    q('.library-file').onclick = openFile

    if (job && !running()) {
      const box = q('.library-series')
      const usable = job.series?.filter((s) => s.suitable) || []
      box.hidden = !usable.some((s) => s.id !== job.chosen)
      box.open = showSeries
      const rows = (job.series || []).map((s) => {
        const row = node(s.suitable && s.id !== job.chosen ? 'button' : 'p', 'library-item')
        const why = s.id === job.chosen ? t.used : t.reasons[s.reason]
        row.append(node('span', '', describe(s)))
        if (why) row.append(node('small', '', why))
        if (row.tagName === 'BUTTON') {
          row.disabled = blocked
          row.onclick = () => attempt(row, () => start(job.path, s.id))
        }
        return row
      })
      box.querySelector('div').replaceChildren(...rows)
      if (showSeries) box.scrollIntoView({ block: 'nearest' })
    }

    browse(folder)
    try {
      const { results } = await json('GET', 'results')
      if (!alive()) return
      q('.library-recent').hidden = !results.length
      q('.library-recent .library-list').replaceChildren(
        ...results.map((result) => {
          const button = node('button', 'library-item')
          button.innerHTML = ic(result.model ? 'model' : 'images')
          const created = new Date(result.created)
          const date = Number.isNaN(+created)
            ? ''
            : created.toLocaleString(language(), { dateStyle: 'medium', timeStyle: 'short' }) + ' · '
          const label = node('span', '', result.label || t.root)
          button.append(label, node('small', '', date + (result.model ? t.withModel : t.imagesOnly)))
          button.onclick = () =>
            attempt(button, async () => {
              label.textContent = t.loading
              try {
                await open(result.id, result.model)
                // Opening something by hand means that a running job must not replace it.
                if (running()) baseline = null
              } finally {
                label.textContent = result.label || t.root
              }
            })
          return button
        }),
      )
    } catch (problem) {
      fail(problem)
    }
  }

  return {
    connect,
    resume,
    refresh,
    openDialog: () => openDialog(),
    get enabled() {
      return enabled
    },
    get title() {
      return text().title
    },
  }
}

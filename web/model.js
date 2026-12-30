import { ic as icon } from './icons.js'
import { createGpuRenderer } from './model-gpu.js'
import { bindModelControls } from './model-controls.js'
import { listParts, partName, pickPart, placeLabels } from './model-names.js'
import { studyHeading, zoomControl } from './ui.js'

const colors = [
  [127, 205, 202],
  [251, 169, 94],
  [128, 159, 242],
  [242, 120, 166],
]

// Pan in model-fit units so a saved view survives resizes and resolution changes.
const fit = (w, h) => Math.min(w / 260, h / 334)

export function createModelSession() {
  return {
    current: {
      yaw: 0,
      pitch: 0,
      zoom: 1,
      panX: 0,
      panY: 0,
      view: 0,
      flags: [true, true, false, true],
      opacity: [100, 100, 100, 100],
    },
    saved: [],
    selected: null,
    removed: null,
    next: 1,
    page: 'saved',
    names: false,
    part: null,
  }
}

// Opaque layers share the original depth buffer. Each translucent layer
// contributes its nearest surface, so it only tints the scene once.
function surfaceGroups({ flags, opacity }) {
  const opaque = [],
    groups = []
  flags.forEach((visible, i) => {
    if (!visible) return
    if (opacity[i] === 100) opaque.push(i)
    else groups.push([i])
  })
  if (opaque.length) groups.unshift(opaque)
  return groups
}

function composite(surfaces) {
  const output = surfaces[0].rgba
  if (surfaces.length === 1) return output
  // Sort at most four fragments front-to-back, reusing the stack and output.
  const stack = []
  for (let p = 0, m = 0; p < output.length; p += 4, m++) {
    let count = 0
    for (let i = 0; i < surfaces.length; i++) {
      const surface = surfaces[i]
      if (!surface.rgba[p + 3]) continue
      let j = count++
      while (j > 0 && stack[j - 1].buffer[m] < surface.buffer[m]) {
        stack[j] = stack[j - 1]
        j--
      }
      stack[j] = surface
    }
    if (!count) continue
    let r = 0,
      g = 0,
      b = 0,
      alpha = 0
    for (let j = 0; j < count && alpha < 1; j++) {
      const { rgba, opacity } = stack[j]
      const weight = (1 - alpha) * opacity
      r += rgba[p] * weight
      g += rgba[p + 1] * weight
      b += rgba[p + 2] * weight
      alpha += weight
    }
    // ImageData expects straight (unpremultiplied) colour.
    output[p] = r / alpha
    output[p + 1] = g / alpha
    output[p + 2] = b / alpha
    output[p + 3] = 255 * alpha
  }
  return output
}

// Orthographic software renderer for devices without WebGL 2.
// Indices address xyz triples in the original model. Preserve the layer order.
function renderer(data) {
  const layers = data.map(({ verts, normals, faces }) => ({
    verts, normals, faces, projected: new Float32Array(verts.length * 2),
  }))
  const surfaces = []
  function draw(W, H, state, groups) {
    surfaces.length = groups.length
    groups.forEach((group, i) => {
      if (surfaces[i]?.buffer.length !== W * H) {
        surfaces[i] = { rgba: new Uint8ClampedArray(W * H * 4), buffer: new Float32Array(W * H) }
      } else {
        surfaces[i].rgba.fill(0)
      }
      surfaces[i].buffer.fill(-Infinity)
      surfaces[i].opacity = state.opacity[group[0]] / 100
      rasterize(W, H, state, group, surfaces[i])
    })
    return composite(surfaces)
  }
  function rasterize(W, H, { yaw, pitch, zoom, panX, panY }, group, { rgba, buffer, opacity }) {
    const unit = fit(W, H),
      s = unit * (zoom * 1.1),
      offsetX = panX * unit,
      offsetY = panY * unit,
      alpha = Math.round(255 * opacity),
      c = Math.cos(yaw),
      a = Math.sin(yaw),
      d = Math.cos(pitch),
      b = Math.sin(pitch),
      stride = 6
    for (const ix of group) {
      const { verts: v, normals: n, faces: triangles, projected: P } = layers[ix],
        L = v.length / 3
      let [r, g, bl] = colors[ix]
      for (let i = 0; i < L; i++) {
        let j = 3 * i,
          o = i * stride,
          x = v[j],
          y = v[j + 1],
          z = v[j + 2],
          z0 = a * x + c * z
        P[o] = W / 2 + offsetX + s * (c * x - a * z)
        P[o + 1] = H / 2 + offsetY - s * (d * y - b * z0)
        P[o + 2] = b * y + d * z0
        let nx = c * n[j] - a * n[j + 2],
          ty = a * n[j] + c * n[j + 2],
          ny = d * n[j + 1] - b * ty,
          nz = b * n[j + 1] + d * ty
        const diffuse = Math.max(0, -0.52 * nx + 0.66 * ny + 0.54 * nz),
          edge = Math.pow(Math.max(0, 1 - Math.max(nz, 0)), 3),
          spec = Math.pow(Math.max(0, -0.285 * nx + 0.376 * ny + 0.881 * nz), 24)
        const sh = 0.5 + 0.51 * diffuse + 0.1 * ny + 0.05 * nz
        const glow = 16 * spec + 23 * edge
        P[o + 3] = r * sh + glow
        P[o + 4] = g * sh + glow
        P[o + 5] = bl * sh + glow
      }
      for (let t = 0; t < triangles.length; t += 3) {
        let i = triangles[t] * stride,
          j = triangles[t + 1] * stride,
          k = triangles[t + 2] * stride
        const x = P[i],
          y = P[i + 1],
          x1 = P[j],
          y1 = P[j + 1],
          x2 = P[k],
          y2 = P[k + 1]
        const dx = x1 - x,
          dy = y1 - y,
          hx = x2 - x,
          hy = y2 - y,
          det = dx * hy - dy * hx
        if (det >= -1e-8) continue
        const xlo = Math.max(0, Math.ceil(Math.min(x, x1, x2))),
          xhi = Math.min(W - 1, Math.floor(Math.max(x, x1, x2)))
        const ylo = Math.max(0, Math.ceil(Math.min(y, y1, y2))),
          yhi = Math.min(H - 1, Math.floor(Math.max(y, y1, y2)))
        const du = hy / det,
          dv = -dy / det
        for (let yy = ylo; yy <= yhi; yy++) {
          let u = ((xlo - x) * hy - (yy - y) * hx) / det,
            vv = ((yy - y) * dx - (xlo - x) * dy) / det
          for (let xx = xlo; xx <= xhi; xx++, u += du, vv += dv) {
            const f = 1 - u - vv
            if (u < -0.00001 || vv < -0.00001 || f < -0.00001) continue
            const z = f * P[i + 2] + u * P[j + 2] + vv * P[k + 2],
              m = yy * W + xx
            if (z <= buffer[m]) continue
            buffer[m] = z
            const p = 4 * m
            rgba[p] = f * P[i + 3] + u * P[j + 3] + vv * P[k + 3]
            rgba[p + 1] = f * P[i + 4] + u * P[j + 4] + vv * P[k + 4]
            rgba[p + 2] = f * P[i + 5] + u * P[j + 5] + vv * P[k + 5]
            rgba[p + 3] = alpha
          }
        }
      }
    }
  }
  return draw
}

const labels = {
  en: {
    title: 'Spine model',
    source: 'Synthetic demo',
    imported: 'Local model',
    layers: 'Anatomy',
    names: ['Vertebrae', 'Discs', 'Spinal canal', 'Spinal cord'],
    view: 'View',
    views: ['Front', 'Side', 'Back'],
    reset: 'Reset view',
    labels: 'Show names',
    zoomIn: 'Zoom in',
    zoomOut: 'Zoom out',
    guide: 'Point at a part to name it · Drag to rotate · Scroll to zoom · Shift + drag to pan',
    touch: 'Tap a part to name it · Drag to rotate · Pinch to zoom',
    keys: '3D model. Use arrow keys to rotate, plus and minus to zoom, and Home to reset.',
    notice: 'About the model',
    details:
      'This example uses geometric shapes generated in your browser. It contains no patient scans.',
    local: 'This model comes from your local file. Structures may be incomplete or mislabeled.',
    limits: 'For visualization only. Do not use for diagnosis.',
    error: 'The local 3D model is unavailable.',
  },
  de: {
    title: 'Wirbelsäule',
    source: 'Synthetische Demo',
    imported: 'Lokales Modell',
    layers: 'Anatomie',
    names: ['Wirbel', 'Bandscheiben', 'Spinalkanal', 'Rückenmark'],
    view: 'Ansicht',
    views: ['Vorne', 'Seite', 'Hinten'],
    reset: 'Zurücksetzen',
    labels: 'Namen zeigen',
    zoomIn: 'Vergrößern',
    zoomOut: 'Verkleinern',
    guide:
      'Zeigen zum Benennen · Ziehen zum Drehen · Scrollen zum Zoomen · Umschalt + Ziehen zum Verschieben',
    touch: 'Tippen zum Benennen · Ziehen zum Drehen · Mit zwei Fingern zoomen',
    keys: '3D-Modell. Pfeiltasten zum Drehen, Plus und Minus zum Zoomen und Pos1 zum Zurücksetzen.',
    notice: 'Über das Modell',
    details:
      'Diese Demo besteht aus geometrischen Formen, die im Browser erzeugt werden. Sie enthält keine Patientenbilder.',
    local:
      'Das Modell stammt aus Ihrer lokalen Datei. Strukturen können fehlen oder falsch zugeordnet sein.',
    limits: 'Nur zur Veranschaulichung. Nicht zur Diagnose verwenden.',
    error: 'Das lokale 3D-Modell ist nicht verfügbar.',
  },
}

// Keep one set of normals across tab switches, WebGL and the CPU fallback.
// The cache releases each layer with its study.
const preparedLayers = new WeakMap()

function prepareLayer(layer) {
  if (preparedLayers.has(layer)) return preparedLayers.get(layer)
  const { verts: v, faces: indices } = layer
  // Accumulate area-weighted normals exactly once, in source triangle order.
  const n = new Float32Array(v.length)
  for (let i = 0; i < indices.length; i += 3) {
    const a = 3 * indices[i],
      b = 3 * indices[i + 1],
      c = 3 * indices[i + 2]
    if (Math.max(a, b, c) >= v.length) throw new Error('Invalid model index')
    const x = v[b] - v[a],
      y = v[b + 1] - v[a + 1],
      z = v[b + 2] - v[a + 2]
    const x2 = v[c] - v[a],
      y2 = v[c + 1] - v[a + 1],
      z2 = v[c + 2] - v[a + 2]
    const nx = y * z2 - y2 * z,
      ny = z * x2 - z2 * x,
      nz = x * y2 - x2 * y
    for (let j = i; j < i + 3; j++) {
      const k = 3 * indices[j]
      n[k] += nx
      n[k + 1] += ny
      n[k + 2] += nz
    }
  }
  filterNormals(n, indices)
  let radius2 = 0
  for (let i = 0; i < n.length; i += 3) {
    radius2 = Math.max(radius2, v[i] ** 2 + v[i + 1] ** 2 + v[i + 2] ** 2)
    const length = Math.hypot(n[i], n[i + 1], n[i + 2]) || 1
    n[i] /= length
    n[i + 1] /= length
    n[i + 2] /= length
  }
  if (!Number.isFinite(radius2)) throw new Error('Invalid model coordinates')
  const prepared = { ...layer, normals: n, radius: Math.sqrt(radius2) }
  preparedLayers.set(layer, prepared)
  return prepared
}

const mounts = new WeakMap()
function createSurfaceRenderer(layers) {
  const data = layers.map(prepareLayer)
  const gpu = createGpuRenderer(data, colors)
  let cpu
  return {
    draw(ctx, w, h, state, groups = surfaceGroups(state)) {
      if (gpu?.draw(ctx, w, h, state)) {
        ctx.canvas.dataset.renderer = 'webgl2'
        return
      }
      cpu ??= renderer(data)
      ctx.putImageData(new ImageData(cpu(w, h, state, groups), w, h), 0, 0)
      ctx.canvas.dataset.renderer = 'cpu'
    },
    dispose() {
      gpu?.dispose()
      cpu = null
    },
  }
}

export function mountModel(container, lang, session, { model, demo }) {
  mounts.get(container)?.()
  const text = labels[lang] || labels.en
  const root = document.createElement('div')
  root.className = 'sr3d'
  container.replaceChildren(root)
  const layers = model()
  const available = layers.map((layer) => Boolean(layer.faces.length))
  const viewer = createSurfaceRenderer(layers)
  let observer, frame, naming, busyTimer
  function cleanup() {
    observer?.disconnect()
    cancelAnimationFrame(frame)
    cancelAnimationFrame(naming)
    clearTimeout(busyTimer)
    viewer?.dispose()
    root.remove()
    if (mounts.get(container) === cleanup) mounts.delete(container)
  }
  mounts.set(container, cleanup)
  // The markup contains fixed translations and local icons only.
  root.innerHTML = `
 <div class="sr3d-controls rail">
  ${studyHeading(text.title, demo ? text.source : text.imported)}
  <div class="sr3d-filters" role="group" aria-label="${text.layers}">
   <h3>${text.layers}</h3>
   <div class="sr3d-toggles">
    ${text.names.map((name) => `<button type="button"><i aria-hidden="true"></i>${name}<span>${icon('eye')}${icon('hidden')}</span></button>`).join('')}
   </div>
  </div>
  <div class="sr3d-presets" role="group" aria-label="${text.view}">
   <h3>${text.view}</h3>
   <div class="sr3d-views segments">${text.views.map((name) => `<button type="button">${name}</button>`).join('')}</div>
  </div>
  <div class="sr3d-extras"></div>
  <div class="sr3d-note">
   <strong>${icon('info')}${text.notice}</strong>
   <p>${demo ? text.details : text.local}</p>
   <p>${text.limits}</p>
  </div>
 </div>
 <div class="sr3d-stage stage">
  <canvas tabindex="0" aria-label="${text.keys}"></canvas>
  <div class="sr3d-names"><svg aria-hidden="true"></svg><output></output></div>
  <div class="sr3d-tools">
   ${zoomControl(text)}
   <button type="button" class="sr3d-label">${text.labels}</button>
   <button type="button" class="sr3d-reset">${icon('reset')}${text.reset}</button>
  </div>
  <div class="sr3d-hint"><span>${text.guide}</span><span>${text.touch}</span></div>
 </div>`
  const canvas = root.querySelector('.sr3d-stage canvas'),
    context = canvas.getContext('2d')
  const toggles = [...root.querySelectorAll('.sr3d-toggles button')]
  toggles.forEach((b, i) => b.style.setProperty('--layer', 'rgb(' + colors[i].join(',') + ')'))
  const views = [...root.querySelectorAll('.sr3d-views button')]
  const [minus, plus] = root.querySelectorAll('.sr3d-tools button')
  const reset = root.querySelector('.sr3d-reset')
  const readout = root.querySelector('.sr3d-tools output')
  const overlay = root.querySelector('.sr3d-names')
  const tip = overlay.querySelector('output')
  const nameToggle = root.querySelector('.sr3d-label')
  const parts = listParts(layers)
  const fullName = (part) => partName(part.code, lang)?.full || text.names[part.layer]
  // Vertebrae can be labeled together. Every other part gets its tag when selected.
  const tags = parts.map((part) => {
    const tag = document.createElement('span')
    tag.textContent = partName(part.code, lang)?.short || text.names[part.layer]
    tag.hidden = true
    overlay.append(tag)
    const [line, path, dot] = ['g', 'path', 'circle'].map((name) =>
      document.createElementNS('http://www.w3.org/2000/svg', name),
    )
    dot.setAttribute('r', 3.5)
    line.append(path, dot)
    line.style.display = 'none'
    overlay.querySelector('svg').append(line)
    return { tag, line }
  })
  const named = parts.map((part) => part.layer === 0 && part.code > 0)
  nameToggle.hidden = !named.some(Boolean)
  let hover = null,
    press = null
  const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n))
  const pointers = new Map()
  const state = session.current
  state.flags = state.flags.map((enabled, i) => enabled && available[i])
  if (!state.flags.some(Boolean)) state.flags[available.indexOf(true)] = true
  toggles.forEach((button, i) => {
    button.hidden = !available[i]
  })
  const syncControls = bindModelControls(root.querySelector('.sr3d-extras'), {
    session,
    lang,
    names: text.names,
    available,
    colors,
    thumbnail: () => {
      // Flush a pending frame before sampling. Keep pixels, never a reference
      // to the old canvas or its event handlers across a model remount.
      if (frame) {
        cancelAnimationFrame(frame)
        render()
      }
      const thumb = document.createElement('canvas')
      const w = (thumb.width = 112),
        h = (thumb.height = 96)
      const ctx = thumb.getContext('2d')
      const scale = Math.min(w / canvas.width, h / canvas.height)
      const width = canvas.width * scale,
        height = canvas.height * scale
      ctx.imageSmoothingQuality = 'high'
      ctx.drawImage(canvas, (w - width) / 2, (h - height) / 2, width, height)
      return ctx.getImageData(0, 0, w, h)
    },
    update: (interactive) => {
      sync()
      refresh(interactive)
    },
  })
  let moving = false
  function render() {
    frame = 0
    const w = canvas.clientWidth,
      h = canvas.clientHeight
    if (!w || !h) return
    const groups = surfaceGroups(state)
    // Keep the original total colour + depth budget even on a Retina display.
    const ratio = Math.min(
      moving ? 1 : Math.max(1.5, devicePixelRatio),
      2.3,
      Math.sqrt(6500000 / (w * h * groups.length)),
    )
    const W = Math.round(w * ratio),
      H = Math.round(h * ratio)
    if (canvas.width !== W || canvas.height !== H) {
      canvas.width = W
      canvas.height = H
    }
    viewer.draw(context, W, H, state, groups)
    placeNames(w, h)
  }
  function placeNames(w, h) {
    overlay.style.height = h + 'px'
    const unit = fit(w, h)
    const wanted = parts.flatMap((_, i) => (session.part === i || (session.names && named[i]) ? [i] : []))
    tags.forEach(({ tag, line }, i) => {
      tag.hidden = !wanted.includes(i)
      line.style.display = 'none'
    })
    const placed = placeLabels(parts, wanted, state, {
      w,
      h,
      scale: unit * state.zoom * 1.1,
      x: w / 2 + state.panX * unit,
      y: h / 2 + state.panY * unit,
      widths: tags.map(({ tag }) => tag.offsetWidth),
    })
    for (const { tag } of tags) tag.hidden = true
    for (const { index, side, anchor, x, y } of placed) {
      const { tag, line } = tags[index]
      const selected = session.part === index
      tag.hidden = false
      tag.classList.toggle('selected', selected)
      tag.classList.toggle('before', side < 0)
      tag.style.left = x + 'px'
      tag.style.top = y + 'px'
      line.style.display = ''
      line.classList.toggle('active', selected)
      line.firstChild.setAttribute('d', `M${x - side * 4} ${y}L${x - side * 16} ${y}L${anchor.join(' ')}`)
      line.lastChild.setAttribute('cx', anchor[0])
      line.lastChild.setAttribute('cy', anchor[1])
    }
    const part = hover && !pointers.size ? partAt(hover) : -1
    tip.hidden = part < 0
    if (part < 0) return
    tip.textContent = fullName(parts[part])
    tip.style.left = clamp(hover[0], 60, Math.max(60, w - 60)) + 'px'
    tip.style.top = Math.max(hover[1], 44) + 'px'
  }
  function partAt([px, py]) {
    const w = canvas.clientWidth,
      h = canvas.clientHeight
    const unit = fit(w, h),
      s = unit * state.zoom * 1.1
    const x = (px - w / 2 - state.panX * unit) / s,
      y = -(py - h / 2 - state.panY * unit) / s
    return parts.indexOf(pickPart(layers, parts, state, x, y))
  }
  // Only the overlay changes while pointing, so leave the rendered surface alone.
  function refreshNames() {
    naming ||= requestAnimationFrame(() => {
      naming = 0
      placeNames(canvas.clientWidth, canvas.clientHeight)
    })
  }
  function local(e) {
    const box = canvas.getBoundingClientRect()
    return [e.clientX - box.left, e.clientY - box.top]
  }
  function refresh(interactive = false) {
    if (interactive) {
      moving = true
      clearTimeout(busyTimer)
      busyTimer = setTimeout(() => {
        moving = false
        refresh()
      }, 130)
    }
    if (!frame) frame = requestAnimationFrame(render)
  }
  function sync() {
    const { flags, view, zoom } = state
    syncControls()
    toggles.forEach((b, i) => {
      b.setAttribute('aria-pressed', String(flags[i]))
      b.setAttribute(
        'aria-disabled',
        String(!available[i] || (flags[i] && flags.filter(Boolean).length === 1)),
      )
    })
    views.forEach((b, i) => b.setAttribute('aria-pressed', String(i === view)))
    nameToggle.setAttribute('aria-pressed', String(session.names))
    readout.textContent = Math.round(zoom * 100) + '%'
    minus.disabled = zoom <= 0.5
    plus.disabled = zoom >= 4
  }
  function preset(index) {
    state.view = index
    state.yaw = (index * Math.PI) / 2
    state.pitch = state.panX = state.panY = 0
    state.zoom = 1
    sync()
    refresh()
  }
  function rotate(dx, dy) {
    state.view = -1
    state.yaw -= dx
    state.pitch = clamp(state.pitch + dy, -Math.PI / 2, Math.PI / 2)
    sync()
    refresh(true)
  }
  function adjust(factor) {
    const next = clamp(state.zoom * factor, 0.5, 4)
    state.panX *= next / state.zoom
    state.panY *= next / state.zoom
    state.zoom = next
    sync()
    refresh(true)
  }
  function pan(dx, dy) {
    const unit = fit(canvas.clientWidth, canvas.clientHeight) || 1
    state.panX += dx / unit
    state.panY += dy / unit
    sync()
    refresh(true)
  }
  toggles.forEach(
    (b, i) =>
      (b.onclick = () => {
        if (b.getAttribute('aria-disabled') === 'true') return
        state.flags[i] = !state.flags[i]
        sync()
        refresh()
      }),
  )
  views.forEach((b, i) => (b.onclick = () => preset(i)))
  minus.onclick = () => adjust(1 / 1.2)
  plus.onclick = () => adjust(1.2)
  reset.onclick = () => preset(0)
  nameToggle.onclick = () => {
    session.names = !session.names
    sync()
    refreshNames()
  }
  canvas.onpointerdown = (e) => {
    if (e.button !== 0) return
    canvas.setPointerCapture(e.pointerId)
    pointers.set(e.pointerId, [e.clientX, e.clientY])
    press = pointers.size === 1 ? [e.clientX, e.clientY] : null
    refreshNames()
  }
  canvas.onpointermove = (e) => {
    const prev = pointers.get(e.pointerId)
    hover = e.pointerType === 'touch' ? null : local(e)
    if (!prev) {
      refreshNames()
      return
    }
    // A press that travels is a rotation, not a selection.
    if (press && Math.hypot(e.clientX - press[0], e.clientY - press[1]) > 5) press = null
    const dx = e.clientX - prev[0],
      dy = e.clientY - prev[1]
    pointers.set(e.pointerId, [e.clientX, e.clientY])
    if (pointers.size === 2) {
      const other = [...pointers.keys()].find((id) => id !== e.pointerId)
      const [x, y] = pointers.get(other)
      const dist = Math.hypot(x - prev[0], y - prev[1])
      if (dist > 5) adjust(Math.hypot(x - e.clientX, y - e.clientY) / dist)
      pan(dx / 2, dy / 2)
    } else if (e.shiftKey) {
      pan(dx, dy)
    } else if (pointers.size === 1) rotate(dx * 0.012, dy * 0.012)
  }
  canvas.onpointerup = (e) => {
    pointers.delete(e.pointerId)
    if (press) {
      const part = partAt(local(e))
      session.part = part < 0 || part === session.part ? null : part
    }
    press = null
    refreshNames()
  }
  canvas.onpointercancel = canvas.onlostpointercapture = (e) => {
    pointers.delete(e.pointerId)
    press = null
    refreshNames()
  }
  canvas.onpointerleave = () => {
    hover = null
    refreshNames()
  }
  canvas.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault()
      e.stopPropagation()
      const amount = e.deltaY * (e.deltaMode === 0 ? 1 : 16)
      adjust(Math.exp(-clamp(amount, -120, 120) * (e.ctrlKey ? 0.009 : 0.002)))
    },
    { passive: false },
  )
  canvas.onkeydown = (e) => {
    switch (e.key) {
      case 'ArrowLeft':
        rotate(-0.15, 0)
        break
      case 'ArrowRight':
        rotate(0.15, 0)
        break
      case 'ArrowUp':
        rotate(0, -0.12)
        break
      case 'ArrowDown':
        rotate(0, 0.12)
        break
      case '+':
      case '=':
        adjust(1.2)
        break
      case '-':
        adjust(1 / 1.2)
        break
      case 'Home':
        preset(0)
        break
      default:
        return
    }
    e.preventDefault()
    e.stopPropagation()
  }
  observer = new ResizeObserver(() => refresh())
  observer.observe(canvas)
  sync()
  refresh()
  return cleanup
}

// A small amount of normal averaging reduces distracting voxel stair-steps
// in the lighting. Positions, triangle connectivity and slice cuts stay exact.
// Only edge neighbours contribute. Independent parts never share indices.
function filterNormals(normals, indices) {
  const next = new Float32Array(normals.length)
  function unit(a) {
    for (let i = 0; i < a.length; i += 3) {
      const size = Math.hypot(a[i], a[i + 1], a[i + 2]) || 1
      a[i] /= size
      a[i + 1] /= size
      a[i + 2] /= size
    }
  }
  unit(normals)
  for (let pass = 0; pass < 3; pass++) {
    next.fill(0)
    for (let t = 0; t < indices.length; t += 3) {
      for (let j = 0; j < 3; j++) {
        const a = 3 * indices[t + j],
          b = 3 * indices[t + ((j + 1) % 3)]
        const dot =
          normals[a] * normals[b] + normals[a + 1] * normals[b + 1] + normals[a + 2] * normals[b + 2]
        if (dot < 0.25) continue
        for (let k = 0; k < 3; k++) {
          next[a + k] += normals[b + k]
          next[b + k] += normals[a + k]
        }
      }
    }
    for (let i = 0; i < normals.length; i++) normals[i] = 4 * normals[i] + next[i]
    unit(normals)
  }
}

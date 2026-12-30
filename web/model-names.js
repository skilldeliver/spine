// Names come from this fixed TotalSpineSeg table. A model file only supplies label numbers.
const words = {
  en: { bone: 'Vertebra', disc: 'Disc', sacrum: 'Sacrum' },
  de: { bone: 'Wirbel', disc: 'Bandscheibe', sacrum: 'Kreuzbein' },
}
const range = (first, prefix, n) => Array.from({ length: n }, (_, i) => [first + i, prefix + (i + 1)])
const bones = new Map([...range(11, 'C', 7), ...range(21, 'T', 12), ...range(41, 'L', 6)])
const discs = new Map([
  ...[63, 64, 65, 66, 67].map((code, i) => [code, `C${i + 2}–C${i + 3}`]),
  [71, 'C7–T1'],
  ...Array.from({ length: 11 }, (_, i) => [72 + i, `T${i + 1}–T${i + 2}`]),
  [91, 'T12–L1'],
  ...Array.from({ length: 5 }, (_, i) => [92 + i, `L${i + 1}–L${i + 2}`]),
  [100, 'L5–S'],
])

export function partName(code, lang) {
  const t = words[lang] || words.en
  if (code === 50) return { short: t.sacrum, full: t.sacrum }
  if (bones.has(code)) return { short: bones.get(code), full: `${t.bone} ${bones.get(code)}` }
  if (discs.has(code)) return { short: discs.get(code), full: `${t.disc} ${discs.get(code)}` }
  return null
}

// One entry per anatomical part. The bounding sphere keeps pointer lookups cheap and a
// sample of the surface is enough to place labels.
export function listParts(layers) {
  return layers.flatMap(({ verts: v, faces, parts }, layer) => {
    let start = 0
    return (parts || [[0, faces.length / 3]]).flatMap(([code, stop]) => {
      const from = start * 3,
        to = stop * 3
      start = stop
      if (from === to) return []
      const center = [0, 0, 0]
      for (let i = from; i < to; i++)
        for (let k = 0; k < 3; k++) center[k] += v[3 * faces[i] + k] / (to - from)
      let radius = 0
      for (let i = from; i < to; i++) {
        const j = 3 * faces[i]
        radius = Math.max(radius, Math.hypot(v[j] - center[0], v[j + 1] - center[1], v[j + 2] - center[2]))
      }
      const points = []
      const step = Math.max(1, Math.floor((to - from) / 1500))
      for (let i = from; i < to; i += step) {
        const j = 3 * faces[i]
        points.push([v[j], v[j + 1], v[j + 2]])
      }
      return [{ layer, code, from, to, center, radius, points }]
    })
  })
}

// The same orthographic view as both renderers, in model units with y pointing up.
function camera({ yaw, pitch }) {
  const c = Math.cos(yaw),
    a = Math.sin(yaw),
    d = Math.cos(pitch),
    b = Math.sin(pitch)
  return (x, y, z) => [c * x - a * z, d * y - b * (a * x + c * z), b * y + d * (a * x + c * z)]
}

// Lay the names out in one column beside the model. Each gets an anchor on the edge of
// its own part, so the lines stay short and nearly level.
export function placeLabels(parts, wanted, state, { w, h, scale, x: x0, y: y0, widths }) {
  const view = camera(state)
  const flat = (point) => {
    const [x, y] = view(...point)
    return [x0 + scale * x, y0 - scale * y]
  }
  // The front of the body has the clearest outline from the side. Otherwise use the right.
  const side = Math.sin(state.yaw) > 0.3 ? -1 : 1
  const shapes = new Map()
  let edge = -Infinity
  parts.forEach((part, i) => {
    if (!state.flags[part.layer]) return
    const points = part.points.map(flat)
    shapes.set(i, points)
    for (const [x] of points) edge = Math.max(edge, side * x)
  })
  const labels = wanted.filter((i) => shapes.has(i))
  const width = Math.max(0, ...labels.map((i) => widths[i]))
  const limit = side > 0 ? w - width - 12 : -(width + 12)
  const column = Math.min(edge + 36, limit)
  const result = []
  for (const i of labels) {
    const inside = shapes
      .get(i)
      .filter(([x, y]) => x >= 0 && x <= w && y >= 0 && y <= h && side * x < column - 16)
    if (!inside.length) continue
    // Average the outermost points first, so the line meets the middle of an edge, not a corner.
    const reach = parts[i].radius * scale
    const outer = Math.max(...inside.map(([x]) => side * x))
    const rim = inside.filter(([x]) => side * x > outer - 0.2 * reach)
    const middle = rim.reduce((sum, [, y]) => sum + y / rim.length, 0)
    const near = inside.filter(([, y]) => Math.abs(y - middle) < 0.1 * reach)
    const anchor = (near.length ? near : rim).reduce((p, q) => (side * q[0] > side * p[0] ? q : p))
    result.push({ index: i, side, anchor, x: side * column, y: anchor[1] })
  }
  // Keep the order of the anchors and leave room for each line of text.
  const gap = 26
  result.sort((a, b) => a.y - b.y)
  let next = gap / 2 + 4
  for (const item of result) {
    item.y = Math.max(item.y, next)
    next = item.y + gap
  }
  next = h - gap / 2 - 4
  for (const item of result.toReversed()) {
    item.y = Math.min(item.y, next)
    next = item.y - gap
  }
  return result
}

// Return the part whose visible surface is nearest to the viewer at (x, y).
export function pickPart(layers, parts, state, x, y) {
  const view = camera(state)
  let best = null,
    nearest = -Infinity
  for (const part of parts) {
    if (!state.flags[part.layer]) continue
    const [cx, cy, cz] = view(...part.center)
    if (Math.hypot(cx - x, cy - y) > part.radius || cz + part.radius < nearest) continue
    const { verts: v, faces } = layers[part.layer]
    const corner = (i) => {
      const j = 3 * faces[i]
      return view(v[j], v[j + 1], v[j + 2])
    }
    for (let i = part.from; i < part.to; i += 3) {
      const [x0, y0, z0] = corner(i),
        [x1, y1, z1] = corner(i + 1),
        [x2, y2, z2] = corner(i + 2)
      const det = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
      if (det <= 1e-8) continue // Facing away, as in the renderers.
      const u = ((x - x0) * (y2 - y0) - (y - y0) * (x2 - x0)) / det,
        w = ((x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)) / det
      if (u < 0 || w < 0 || u + w > 1) continue
      const z = z0 + u * (z1 - z0) + w * (z2 - z0)
      if (z > nearest) {
        nearest = z
        best = part
      }
    }
  }
  return best
}

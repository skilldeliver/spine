// The only source of input is a File chosen by the user. Never render file text as markup.
function check(ok) {
  if (!ok) throw new Error('Unsupported file')
}
const size = (n, limit) => Number.isInteger(n) && n > 0 && n <= limit
const positive = (n) => Number.isFinite(n) && n > 0 && n < 10000
const vector = (items, n) => Array.isArray(items) && items.length === n && items.every(Number.isFinite)

// Match the converter's tolerance for two perpendicular unit direction vectors.
function validOrientation(values) {
  if (!vector(values, 6)) return false
  const [x, y, z, a, b, c] = values
  return (
    Math.abs(x * x + y * y + z * z - 1) < 1e-4 &&
    Math.abs(a * a + b * b + c * c - 1) < 1e-4 &&
    Math.abs(x * a + y * b + z * c) < 1e-4
  )
}

function decode(s) {
  check(typeof s === 'string')
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(s).buffer
  const raw = atob(s)
  const bytes = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i)
  return bytes.buffer
}

function fromImages(items) {
  let count = 0,
    bytes = 0
  check(Array.isArray(items) && size(items.length, 32))
  const series = items.map(({ title, images }, index) => {
    check(['Axial', 'Sagittal', 'Coronal', 'Oblique'].includes(title))
    check(Array.isArray(images) && size(images.length, 512 - count))
    count += images.length
    const frames = images.map(
      ({ rows, cols, spacing, thickness, orientation, width, center, pixels }) => {
        check(size(rows, 2048) && size(cols, 2048) && vector(spacing, 2) && spacing.every(positive))
        check(positive(thickness) && validOrientation(orientation))
        check(Number.isFinite(width) && width >= 1 && Number.isFinite(center))
        const length = rows * cols * 2
        bytes += length
        check(
          bytes <= 128 * 1024 ** 2 &&
            typeof pixels === 'string' &&
            pixels.length === Math.ceil(length / 3) * 4,
        )
        const buffer = decode(pixels)
        check(buffer.byteLength === length)
        return {
          rows,
          cols,
          spacing,
          thickness,
          orientation,
          width,
          center,
          readPixels: () => new Uint16Array(buffer),
        }
      },
    )
    return { number: index + 1, title, description: 'MR · ' + title, images: frames }
  })
  return { demo: false, series, model: null }
}

// Optional [label number, end triangle] pairs that split a layer into named parts.
function fromParts(items, triangles) {
  check(Array.isArray(items) && size(items.length, 64))
  let last = 0
  const parts = items.map((item) => {
    check(Array.isArray(item) && item.length === 2)
    const [code, stop] = item
    check(size(code, 100) && size(stop, triangles) && stop >= last)
    last = stop
    return [code, stop]
  })
  check(last === triangles)
  return parts
}

function fromMeshes(layers) {
  check(Array.isArray(layers) && layers.length === 4)
  let triangles = 0,
    vertices = 0
  const mesh = layers.map(({ verts, faces, parts }) => {
    check(
      typeof verts === 'string' &&
        typeof faces === 'string' &&
        verts.length + faces.length <= 24 * 1024 ** 2,
    )
    const v = new Float32Array(decode(verts)),
      f = new Uint32Array(decode(faces))
    vertices += v.length / 3
    triangles += f.length / 3
    check(vertices <= 600000 && triangles <= 1000000 && v.length % 3 === 0 && f.length % 3 === 0)
    check(v.every((n) => Number.isFinite(n) && Math.abs(n) < 1000) && f.every((i) => i < v.length / 3))
    check(!v.length === !f.length)
    if (parts === undefined) return { verts: v, faces: f }
    return { verts: v, faces: f, parts: fromParts(parts, f.length / 3) }
  })
  check(triangles > 0)
  return { demo: false, series: [], model: () => mesh }
}

export async function readLocal(file) {
  check(size(file.size, 180 * 1024 ** 2))
  const record = JSON.parse(await file.text())
  if (record.format === 'spine-local-v1') return fromImages(record.series)
  if (record.format === 'spine-model-v1') return fromMeshes(record.layers)
  throw new Error('Unsupported file')
}

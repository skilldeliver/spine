"""Build physical-space masters and a separate four-layer viewer export."""

import argparse
import hashlib
import json
import os
import sys
from base64 import b64decode
from pathlib import Path

import nibabel as nib
import numpy as np
import trimesh as tm
from meshlib import mrmeshnumpy as mrnp
from meshlib import mrmeshpy as mr
from nibabel.affines import apply_affine
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from skimage.measure import marching_cubes
from workspace import Rejected, check, new_run

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import convert_labels as codec

encode = codec.encode
NAMES = ("bone", "disc", "canal", "cord")


def measure(mesh):
    edges = np.bincount(mesh.edges_unique_inverse.ravel())
    obj = mrnp.meshFromFacesVerts(mesh.faces.astype("int32"), mesh.vertices.astype("float32"))
    check(obj.topology.numValidFaces() == len(mesh.faces), "Topology changed on import")
    stats = dict(
        faces=len(mesh.faces),
        components=int(mesh.body_count),
        boundary_loops=int(obj.topology.findNumHoles()),
        open_edges=int((edges == 1).sum()),
        nonmanifold=int((edges > 2).sum()),
        inverted_winding=not mesh.is_winding_consistent,
        crossing_faces=int(mr.findSelfCollidingTrianglesBS(obj).count()),
    )
    return stats, obj


def extract(field, origin, matrix, level=0.5):
    # The binary master uses the classic case table to keep diagonal
    # foreground voxels separate. Check each resulting surface explicitly.
    v, f, _, _ = marching_cubes(
        field, level, method="lorensen", allow_degenerate=False, gradient_direction="ascent"
    )
    mesh = tm.Trimesh(apply_affine(matrix, v + origin), f, process=False)
    if np.linalg.det(matrix[:3, :3]) < 0:
        mesh.invert()
    # Do not fill holes at scan borders or reverse the boundary of cavities.
    return mesh


def part(mask, matrix, root, key, reduce=True):
    # Limit extraction work on highly fragmented inputs.
    crossings = sum(np.count_nonzero(np.diff(mask, axis=i)) for i in range(3))
    check(0 < crossings <= 2_000_000, "No visible boundary or excessive surface complexity.")
    occupied = [
        np.flatnonzero(mask.any(axis=tuple(j for j in range(3) if j != i))) for i in range(3)
    ]
    first = np.array([a[0] for a in occupied])
    last = np.array([a[-1] for a in occupied])
    lo = np.maximum(0, first - 3)
    hi = np.minimum(mask.shape, last + 4)
    bounds = tuple(slice(a, b) for a, b in zip(lo, hi))
    field = mask[bounds].astype("float32")
    cut = bool(np.any(first == 0) or np.any(last == np.array(mask.shape) - 1))
    spacing = nib.affines.voxel_sizes(matrix)
    master = extract(field, lo, matrix)
    master.export(root / (key + ".ply"))
    raw, ref = measure(master)
    best = master
    method = "original"

    def accept(candidate, limit):
        if not len(candidate.faces):
            return False
        try:
            info, obj = measure(candidate)
        except ValueError:
            return False
        if (
            info["nonmanifold"]
            or info["crossing_faces"]
            or info["inverted_winding"]
            or info["components"] != raw["components"]
            or candidate.euler_number != master.euler_number
            or info["boundary_loops"] != raw["boundary_loops"]
            or bool(info["open_edges"]) != cut
        ):
            return False
        if mr.findMaxDistanceSq(ref, obj) > limit**2:
            return False
        # MeshLib's bidirectional estimate covers face interiors and may
        # underestimate the maximum by at most the specified tolerance.
        return np.sqrt(mr.findHausdorffDistance(ref, obj, 0.04).distSq) + 0.04 <= limit

    # Keep smoothing sub-voxel, in physical units. Never smooth across instances.
    level = 0.53 if reduce else 0.62
    # Keep the Gaussian under half a voxel even on the finer model grid.
    # Retry a gentler kernel before falling back to an unmodified master.
    for fraction in (0.43, 0.36, 0.25):
        sigma = min(0.43, fraction * spacing.min())
        soft = ndi.gaussian_filter(field, sigma / spacing, mode="nearest")
        if soft.max() <= level or soft.min() >= level:
            continue
        candidate = extract(soft, lo, matrix, level)
        if accept(candidate, 0.55):
            best = candidate
            method = "smoothed" if reduce else "smoothed+inset"
            break
    if reduce and len(best.faces) > 1000 and not cut:
        for fraction in [0.36, 0.65]:
            candidate = best.simplify_quadric_decimation(face_count=int(len(best.faces) * fraction))
            if accept(candidate, 0.60):
                best = candidate
                method += "+reduced"
                break
    stats, display = measure(best)
    best.export(root / (key + "-display.ply"))
    return best, dict(
        key=key,
        master=raw,
        display=stats,
        crop=cut,
        method=method,
        voxels=int(mask.sum()),
        surface_upper_mm=(
            float(np.sqrt(mr.findHausdorffDistance(ref, display, 0.04).distSq)) + 0.04
            if best is not master
            else 0.0
        ),
        max_vertex_to_surface_mm=float(np.sqrt(mr.findMaxDistanceSq(ref, display))),
    )


def combine(parts):
    vertices = []
    faces = []
    offset = 0
    for part in parts:
        vertices.append(part.vertices)
        faces.append(part.faces + offset)
        offset += len(part.vertices)
    return dict(
        verts=encode(np.vstack(vertices), "<f4") if parts else "",
        faces=encode(np.vstack(faces), "<u4") if parts else "",
        ends=np.cumsum([len(p.faces) * 3 for p in parts]).tolist(),
    )


def contacts(meshes):
    shapes = []
    pairs = {}
    for name, mesh in meshes.items():
        if name == "cord-01" and "canal-01" in meshes:  # The canal envelope includes cord.
            continue
        _, obj = measure(mesh)
        for key, prior, bounds in shapes:
            if np.any(mesh.bounds[0] > bounds[1]) or np.any(mesh.bounds[1] < bounds[0]):
                continue
            count = len(mr.findCollidingTriangles(obj, prior))
            if count:
                pairs[key + "/" + name] = count
        shapes.append((name, obj, mesh.bounds))
    return pairs


def collisions(root, stats):
    result = [
        contacts(
            {
                info["key"]: tm.load_mesh(root / (info["key"] + suffix + ".ply"), process=False)
                for info in stats
            }
        )
        for suffix in ("", "-display")
    ]
    (root / "contacts.json").write_text(
        json.dumps(dict(master=result[0], display=result[1]), indent=2)
    )
    return {key for pair in result[1] for key in pair.split("/")}


def build_parts(labels, groups, matrix, root):
    stats = []
    for name, codes in zip(NAMES, groups, strict=True):
        for index, code in enumerate(codes):
            key = f"{name}-{index + 1:02d}"
            mask = np.isin(labels, code)
            if not mask.any():
                continue
            _, info = part(mask, matrix, root, key)
            info["label"] = code
            stats.append(info)

    # Retry contacts without simplification and with a slightly inset isosurface.
    # An unaccepted retry must leave the previous display surface in place.
    for _ in range(len(stats) + 1):
        touching = collisions(root, stats)
        changed = False
        for i, info in enumerate(stats):
            if info["key"] in touching and not info.get("retried"):
                mask = np.isin(labels, info["label"])
                _, attempt = part(mask, matrix, root, info["key"], reduce=False)
                if "inset" in attempt["method"]:
                    stats[i] = attempt
                else:
                    _, stats[i] = part(mask, matrix, root, info["key"])
                stats[i]["label"] = info["label"]
                stats[i]["retried"] = True
                changed = True
        if not changed:
            break

    for p in stats:
        p["contact"] = p["key"] in touching
    (root / "checks.json").write_text(json.dumps(stats, indent=2, allow_nan=False))
    meshes = {
        p["key"]: tm.load_mesh(root / (p["key"] + "-display.ply"), process=False) for p in stats
    }
    return group_layers(meshes, stats), stats


def group_layers(meshes, stats):
    layers = []
    for group in NAMES:
        members = [p for p in stats if p["key"].startswith(group + "-")]
        layer = combine([meshes[p["key"]] for p in members])
        layer["codes"] = [int(p["label"][0]) for p in members]
        layers.append(layer)
    return layers


def polish(mask, matrix):
    """Blur lightly, close cuts at the scan border, then relax without losing volume."""
    occupied = np.argwhere(mask)
    lo = np.maximum(0, occupied.min(axis=0) - 6)
    hi = np.minimum(mask.shape, occupied.max(axis=0) + 7)
    field = mask[tuple(slice(a, b) for a, b in zip(lo, hi))].astype("float32")
    soft = ndi.gaussian_filter(field, 0.8 / nib.affines.voxel_sizes(matrix), mode="nearest")
    # Blurred neighbours sum to at most one, so a level above half keeps them apart.
    if soft.max() <= 0.52 or soft.min() >= 0.52:
        return None
    # An empty layer around the grid puts a flat cap where the scan ends. Openings inside
    # the scan are part of the prediction and stay open.
    mesh = extract(np.pad(soft, 1), lo - 1, matrix, 0.52)
    relaxed = tm.smoothing.filter_taubin(mesh.copy(), lamb=0.5, nu=0.53, iterations=60)
    return mesh, relaxed.vertices - mesh.vertices


def smooth_parts(labels, stats, matrix, root):
    """Build a separate, better looking copy. Small detached specks can disappear."""
    drafts = {info["key"]: polish(np.isin(labels, info["label"]), matrix) for info in stats}
    weights = {key: np.ones(len(draft[0].vertices)) for key, draft in drafts.items() if draft}
    originals = {
        info["key"]: tm.load_mesh(root / (info["key"] + ".ply"), process=False) for info in stats
    }
    meshes, smoothed, pairs = {}, {}, {}
    pending = set(drafts)
    for reach in (1.0, 2.0, 3.0, 5.0, None):
        for info in stats:
            key = info["key"]
            if key not in pending:
                continue
            mesh = None
            if key in weights:
                mesh = drafts[key][0].copy()
                mesh.vertices = mesh.vertices + drafts[key][1] * weights[key][:, None]
                quality = measure(mesh)[0]
                if (
                    quality["nonmanifold"]
                    or quality["crossing_faces"]
                    or quality["components"] > info["master"]["components"]
                ):
                    mesh = None
            smoothed[key] = mesh is not None
            # Never trade a broken surface for a smoother one.
            meshes[key] = mesh or tm.load_mesh(root / (key + "-display.ply"), process=False)
        pairs = contacts(meshes)
        pending = {key for pair in pairs for key in pair.split("/")}
        if not pending or reach is None:
            break
        # Relax less where two parts nearly touch. Leave the rest of each part alone.
        for pair in pairs:
            first, second = pair.split("/")
            for key, other in ((first, second), (second, first)):
                if key in weights:
                    gap = cKDTree(meshes[other].vertices).query(drafts[key][0].vertices)[0]
                    weights[key] = np.minimum(weights[key], np.clip((gap - reach) / 1.5, 0, 1))
    report = {}
    for info in stats:
        key = info["key"]
        original = originals[key]
        tree = cKDTree(np.vstack((original.vertices, original.triangles_center)))
        # Caps lie just outside the scan grid and have no original surface to compare with.
        grid = apply_affine(np.linalg.inv(matrix), meshes[key].vertices)
        scanned = np.all((grid >= 0) & (grid <= np.array(labels.shape) - 1), axis=1)
        moved = tree.query(meshes[key].vertices[scanned])[0]
        report[key] = dict(
            smoothed=smoothed[key],
            closed=bool(meshes[key].is_watertight),
            cut_by_scan_border=info["crop"],
            components=[info["master"]["components"], int(meshes[key].body_count)],
            moved_median_mm=float(np.median(moved)),
            moved_p99_mm=float(np.percentile(moved, 99)),
        )
    (root / "smooth.json").write_text(json.dumps(dict(parts=report, contacts=pairs), indent=2))
    return group_layers(meshes, stats)


def arrays(layer):
    vertices = np.frombuffer(b64decode(layer["verts"]), "<f4").reshape(-1, 3)
    faces = np.frombuffer(b64decode(layer["faces"]), "<u4").reshape(-1, 3)
    return vertices, faces


def review_bones(layer, review=None):
    """Only allow explicit, size-checked exclusions on this exact bone surface."""
    surface = {key: value for key, value in layer.items() if key != "codes"}
    digest = hashlib.sha256(json.dumps(surface, sort_keys=True).encode()).hexdigest()
    vertices, faces = arrays(layer)
    edges = np.vstack((faces[:, :2], faces[:, 1:]))
    labels = tm.graph.connected_component_labels(edges, node_count=len(vertices))[faces[:, 0]]
    islands = {}
    start = 0
    for stop in layer["ends"]:
        end = stop // 3
        ids, seeds, counts = np.unique(labels[start:end], return_index=True, return_counts=True)
        for group, seed, count in zip(ids, seeds, counts, strict=True):
            # Ties for the largest connected component are also protected.
            if count < counts.max():
                islands[int(group)] = [int(start + seed), int(count)]
        start = end
    report = {"sha256": digest, "candidates": list(islands.values()), "islands": []}
    if review is None:
        return report
    check(
        isinstance(review, dict)
        and digest == review.get("sha256")
        and isinstance(review.get("islands"), list),
        "Review does not match the bone layer.",
    )
    keep = np.ones(len(faces), dtype=bool)
    for pair in review["islands"]:
        check(
            isinstance(pair, list) and len(pair) == 2 and all(type(n) is int for n in pair),
            "Invalid island entry.",
        )
        seed, count = pair
        check(0 <= seed < len(faces) and keep[seed], "Invalid or duplicate fragment.")
        group = int(labels[seed])
        check(
            group in islands and islands[group][1] == count,
            "A selected component is protected or its size changed.",
        )
        keep[labels == group] = False
    if not keep.all():
        used, remapped = np.unique(faces[keep].ravel(), return_inverse=True)
        layer.update(
            verts=encode(vertices[used], "<f4"),
            faces=encode(remapped, "<u4"),
            ends=[int(keep[: stop // 3].sum()) * 3 for stop in layer["ends"]],
        )
    report["islands"] = review["islands"]
    return report


def viewer_export(layers):
    """Apply one center and scale across all four display layers."""
    meshes = [arrays(layer) for layer in layers]
    check(
        sum(len(v) for v, _ in meshes) <= codec.MAX_VERTICES
        and sum(len(f) for _, f in meshes) <= codec.MAX_TRIANGLES,
        "The surface exceeds viewer limits. Inspect the private PLY files.",
    )
    low = np.min([v.min(axis=0) for v, _ in meshes if len(v)], axis=0)
    high = np.max([v.max(axis=0) for v, _ in meshes if len(v)], axis=0)
    extent = (high - low).max()
    check(np.isfinite(extent) and extent > 0, "Invalid mesh extent.")
    center = (low + high) / 2
    display = []
    for layer, (vertices, faces) in zip(layers, meshes, strict=True):
        check(
            16 * (len(vertices) + len(faces)) <= codec.MAX_LAYER_BYTES,
            "A layer exceeds the viewer size limit.",
        )
        display.append(
            dict(
                verts=encode((vertices - center) * (240 / extent), "<f4"),
                faces=encode(faces, "<u4"),
            )
        )
        # Label numbers let the viewer name each part. It never displays text from a file.
        if layer.get("codes"):
            ends = [stop // 3 for stop in layer["ends"]]
            display[-1]["parts"] = [list(pair) for pair in zip(layer["codes"], ends, strict=True)]
    return {"format": "spine-model-v1", "layers": display}


def export(source, output, exclude=None, smooth=False):
    check(not (smooth and exclude), "Use --smooth and --exclude in separate runs.")
    labels, linear = codec.read_volume(source)
    image = nib.load(source)
    check(image.header.get_xyzt_units()[0] == "mm", "NIfTI units must be millimetres.")
    basis = linear / np.linalg.norm(linear, axis=0)
    check(np.allclose(basis.T @ basis, np.eye(3), atol=2e-5), "Unsupported shear.")
    # Viewer axes are -R, S, A. Keep physical distances during all mesh checks.
    matrix = np.eye(4)
    matrix[:3, :3] = linear
    matrix[:3, 3] = -linear @ ((np.array(labels.shape) - 1) / 2)
    groups = codec.label_groups(labels, totalspineseg=True)
    review = None
    if exclude is not None:
        check(exclude.is_file() and exclude.stat().st_size <= 1024**2, "Invalid review file.")
        review = json.loads(exclude.read_text())
        check(isinstance(review, dict), "Invalid review file.")
    root = new_run(output)
    np.savetxt(root / "ras-from-mesh.txt", image.affine @ np.linalg.inv(matrix))
    layers, stats = build_parts(labels, groups, matrix, root)
    report = review_bones(layers[0], review)
    (root / "bone-review.json").write_text(json.dumps(report, indent=2))
    result = viewer_export(layers)
    (root / "model.spine-model.json").write_text(json.dumps(result, separators=(",", ":")))
    if smooth:
        result = viewer_export(smooth_parts(labels, stats, matrix, root))
        (root / "model-smooth.spine-model.json").write_text(
            json.dumps(result, separators=(",", ":"))
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path, help="Two-stage integer label volume in mm")
    cli.add_argument("output", type=Path, help="New directory outside version control")
    cli.add_argument("--exclude", type=Path, help="Optional reviewed bone exclusions")
    cli.add_argument(
        "--smooth", action="store_true", help="Also write a smoother copy for display"
    )
    args = cli.parse_args()
    os.umask(0o077)
    try:
        export(args.source, args.output, args.exclude, args.smooth)
    except Rejected as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Mesh export failed. Check the labels, geometry, dependencies and output folder.")
    print(
        "Inspect checks.json and contacts.json before opening model.spine-model.json. Keep all files private."
    )

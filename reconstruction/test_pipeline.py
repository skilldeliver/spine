"""Run with python reconstruction/test_pipeline.py. All inputs are generated here."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import nibabel as nib
import numpy as np
import segment
import surfaces
import workspace


class Pipeline(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "example.nii.gz"

    def image(self, data, affine, target=None):
        image = nib.Nifti1Image(data, affine)
        image.header.set_xyzt_units("mm")
        image.header["descrip"] = b"synthetic-only-header"
        nib.save(image, target or self.path)

    def test_scanner_round_trip_without_resampling(self):
        # Invent an oblique, anisotropic grid, then return a finer prediction
        # through a different index frame. An asymmetric point catches flips.
        affine = np.array([[1.2, -0.6, 0, 7], [0.9, 0.8, 0, 3], [0, 0, 2, -8], [0, 0, 0, 1]])
        data = np.arange(60, dtype="float32").reshape(3, 4, 5)
        self.image(data, affine)
        run = workspace.new_run(self.root / "run")
        volume, back = segment.prepare_input(self.path, "ALS")
        nib.save(volume, run / "input.nii.gz")
        model = nib.load(run / "input.nii.gz")
        self.assertEqual(nib.aff2axcodes(model.affine), ("A", "L", "S"))
        np.testing.assert_array_equal(np.asarray(model.dataobj), data)
        self.assertFalse(bytes(model.header["descrip"]).strip(b"\0"))
        labels = np.zeros((6, 8, 10), dtype="uint8")
        labels[1, 4, 7] = 15
        grid = model.affine @ np.diag([0.5, 0.5, 0.5, 1])
        for stage in ("step1_raw", "step1_cord", "step1_canal", "step2_output"):
            path = run / "prediction" / stage
            path.mkdir(parents=True)
            self.image(labels, grid, path / "input.nii.gz")
        segment.restore(run, back)
        result = nib.load(run / "step2_output.nii.gz")
        self.assertEqual(result.header.get_xyzt_units()[0], "mm")
        np.testing.assert_array_equal(np.asarray(result.dataobj), labels)
        np.testing.assert_allclose(
            result.affine @ [1, 4, 7, 1], affine @ [0.5, 2, 3.5, 1], atol=1e-6
        )

    def test_invalid_transforms(self):
        affine = np.diag([1.0, 2.0, 3.0, 1.0])
        for axes in ("RRS", "LAS", "RAX", "RA"):
            with self.assertRaises(workspace.Rejected):
                segment.frame_transform(affine, axes)
        affine[1, 0] = 0.1
        with self.assertRaises(workspace.Rejected):
            segment.frame_transform(affine)

    def test_output_isolation(self):
        repo = self.root / "repo"
        repo.mkdir()
        (repo / ".git").touch()
        existing = workspace.new_run(self.root / "new")
        for path in (existing, repo / "work", Path(__file__).parent / "work"):
            with self.assertRaises(workspace.Rejected):
                workspace.new_run(path)

    def test_failed_setup_does_not_consume_run_directory(self):
        run = self.root / "run"
        weights = self.root / "weights"
        command = [
            sys.executable, "-B", segment.__file__, "--input", self.path, "--weights", weights, run
        ]

        def rejected(message):
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertNotIn(str(self.root), result.stderr)
            self.assertFalse(run.exists())

        rejected("NIfTI")
        self.image(np.arange(60, dtype="float32").reshape(3, 4, 5), np.eye(4))
        rejected("weights folder")
        weights.mkdir()
        rejected("Missing stage 1")
        path = weights / f"Dataset101_TotalSpineSeg_step1_{segment.RELEASE}.zip"
        path.write_bytes(b"synthetic invalid checkpoint")
        rejected("Unexpected model archive")

    def test_missing_canal_and_invalid_label_retry(self):
        data = np.zeros((20, 20, 20), dtype="uint8")
        data[4:12, 4:12, 4:12] = 3  # Unsupported two-stage code.
        data[6:10, 14:17, :] = 1
        run = self.root / "mesh"
        self.image(data, np.eye(4))
        with self.assertRaisesRegex(workspace.Rejected, "Unknown label"):
            surfaces.export(self.path, run)
        self.assertFalse(run.exists())
        data[data == 3] = 11
        self.image(data, np.eye(4))
        surfaces.export(self.path, run)
        layers = json.loads((run / "model.spine-model.json").read_text())["layers"]
        self.assertEqual(layers[2], {"verts": "", "faces": ""})
        self.assertTrue(layers[3]["faces"])
        self.assertFalse((run / "canal-01.ply").exists())

    def test_two_stage_masks_to_browser(self):
        data = np.zeros((32, 32, 36), dtype="uint8")
        data[4:18, 4:15, 2:15] = 11
        data[4:18, 4:15, 18:31] = 12
        data[6:16, 6:13, 15:18] = 63
        data[7:15, 20:29, :] = 2
        data[9:13, 22:26, :] = 1
        self.image(data, np.diag([-1.0, 1.3, 1.2, 1.0]))
        root = self.root / "mesh"
        surfaces.export(self.path, root, smooth=True)
        checks = json.loads((root / "checks.json").read_text())
        self.assertEqual(len(checks), 5)
        self.assertTrue((root / "contacts.json").is_file())
        for check in checks:
            self.assertLessEqual(check["surface_upper_mm"], 0.60)
            self.assertEqual(check["master"]["components"], check["display"]["components"])
            self.assertEqual(
                check["display"]["open_edges"] > 0, check["key"].startswith(("cord", "canal"))
            )
            self.assertTrue((root / (check["key"] + ".ply")).is_file())
            self.assertTrue((root / (check["key"] + "-display.ply")).is_file())
        record = json.loads((root / "model.spine-model.json").read_text())
        self.assertEqual(set(record), {"format", "layers"})
        self.assertEqual(record["format"], "spine-model-v1")
        self.assertEqual(len(record["layers"]), 4)
        smooth = json.loads((root / "model-smooth.spine-model.json").read_text())
        for model in (record, smooth):
            vertices = []
            for layer, codes in zip(model["layers"], ([11, 12], [63], [2], [1]), strict=True):
                self.assertEqual(set(layer), {"verts", "faces", "parts"})
                v, f = surfaces.arrays(layer)
                self.assertGreater(len(f), 0)
                self.assertLess(f.max(), len(v))
                self.assertEqual([code for code, _ in layer["parts"]], codes)
                self.assertEqual(layer["parts"][-1][1], len(f))
                vertices.append(v)
            self.assertAlmostEqual(
                float(np.ptp(np.vstack(vertices), axis=0).max()), 240, places=3
            )
        report = json.loads((root / "smooth.json").read_text())
        self.assertEqual(report["contacts"], {})
        self.assertTrue(all(part["smoothed"] for part in report["parts"].values()))
        # The canal and cord run through the scan border. Only the smooth copy closes them.
        self.assertTrue(all(part["closed"] for part in report["parts"].values()))
        self.assertTrue(report["parts"]["cord-01"]["cut_by_scan_border"])

    def test_review_only_drops_a_confirmed_small_island(self):
        data = np.zeros((25, 25, 25), dtype=bool)
        data[5:15, 5:14, 4:13] = True
        data[20:22, 16:18, 18:20] = True
        mesh = surfaces.extract(data.astype("float32"), np.zeros(3), np.eye(4))
        layer = surfaces.combine([mesh])
        initial = layer.copy()
        review = surfaces.review_bones(layer)
        self.assertEqual(initial, layer)
        self.assertEqual(len(review["candidates"]), 1)
        seed, size = review["candidates"][0]
        main = len(mesh.faces) - size
        for changes in (
            {"sha256": "stale"},
            {"islands": [[seed, size + 1]]},
            {"islands": [[seed, size], [seed, size]]},
            {"islands": [[0, main]]},
        ):
            with self.assertRaises(workspace.Rejected):
                surfaces.review_bones(layer, {**review, **changes})
            self.assertEqual(layer, initial)
        surfaces.review_bones(layer, {**review, "islands": [[seed, size]]})
        vertices, faces = surfaces.arrays(layer)
        self.assertEqual(len(faces), main)
        self.assertEqual(layer["ends"], [main * 3])
        self.assertLess(faces.max(), len(vertices))


if __name__ == "__main__":
    unittest.main()

"""Test the automatic runner on synthetic images, with a stand-in for the networks."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tests")]
from pydicom.uid import JPEG2000Lossless, SecondaryCaptureImageStorage, generate_uid
from test_find_series import AXIAL, SAGITTAL, classic, save

# Runs the real command line. Only the step that needs the published weights is replaced.
DRIVER = """
import sys, time
sys.path.insert(0, sys.argv[1])
import auto
import nibabel as nib, numpy as np
mode = sys.argv[2]
real = auto.segment
def segment(volume, weights, work, log, progress):
    print("private-library-output", flush=True)
    progress(0.5)
    if mode == "hang":
        auto.HERE = work
        (work / "sleep.py").write_text(
            "import subprocess, sys, pathlib\\n"
            "child = subprocess.Popen(['sleep', '300'])\\n"
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\\n"
            "child.wait()\\n")
        auto.run_tool("sleep.py", work.parent.parent / "pid", log=log)
    if mode in ("memory", "segmentation"):
        auto.run_tool = lambda *a, **k: -9 if mode == "memory" else 1
        return real(volume, weights, work, log, progress)
    image = nib.load(volume)
    labels = np.zeros(image.shape, dtype="uint8")
    if mode != "surfaces":
        labels[4:12, 3:7, 1:-1] = 41
        labels[4:12, 9:13, 1:-1] = 42
    result = nib.Nifti1Image(labels, image.affine)
    result.header.set_xyzt_units("mm")
    (work / "prediction").mkdir()
    nib.save(result, work / "prediction/step2_output.nii.gz")
    return work / "prediction/step2_output.nii.gz"
if mode != "real":
    auto.segment = segment
sys.exit(auto.main(sys.argv[3:]))
"""


class AutoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "private-cd"
        self.source.mkdir()
        self.results = self.root / "results"
        self.weights = self.root / "weights"
        self.weights.mkdir()
        for name in ("Dataset101_TotalSpineSeg_step1", "Dataset102_TotalSpineSeg_step2"):
            (self.weights / f"{name}_r20260730.zip").write_bytes(b"synthetic")
        self.study = generate_uid()

    def series(self, name, **fields):
        size = 16
        pixels = b"".join((n % 200).to_bytes(2, "little") for n in range(size * size))
        classic(self.source / name, self.study, count=fields.pop("count", 8), Rows=size,
                Columns=size, PixelData=pixels, SeriesDescription="private T2 text", **fields)

    def command(self, mode="good", *extra):
        return [sys.executable, "-W", "ignore", "-c", DRIVER, str(HERE), mode,
                "--source", str(self.source), "--results", str(self.results),
                "--weights", str(self.weights), "--label", "Shown name", *extra]

    def run_auto(self, mode="good", *extra, status=0):
        result = subprocess.run(self.command(mode, *extra), capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.check_private(result.stdout)
        self.assertNotIn("Shown name", result.stdout)
        return [json.loads(line) for line in result.stdout.splitlines()]

    def check_private(self, text):
        for private in ("private", "Secret", "1970", "2020", self.study, str(self.root)):
            self.assertNotIn(private, text)

    def names(self, events):
        return [e.get("step") or e["event"] for e in events]

    def test_complete_run_and_reuse(self):
        self.series("a", orientation=SAGITTAL, SeriesNumber=1)
        self.series("b", orientation=AXIAL, SeriesNumber=2)
        before = {p: p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        events = self.run_auto()
        self.assertEqual(self.names(events), ["find", "series", "images", "images", "prepare",
                                              "segment", "progress", "surfaces", "done"])
        listing = next(e for e in events if e["event"] == "series")
        self.assertEqual(listing["chosen"], "s1")
        self.assertEqual(set(listing["items"][0]), {"id", "study", "plane", "weighting", "slices",
                                                    "spacing", "suitable", "reason"})
        key = events[-1]["id"]
        self.assertEqual(events[-1], {"event": "done", "id": key, "model": True})
        root = self.results / key
        self.assertEqual({p.name for p in root.iterdir()}, {
            "images.spine-study.json", "model.spine-model.json", "labels.nii.gz", "result.json"})
        for path in (self.results, root, *root.iterdir()):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path.name)
        text = (root / "result.json").read_text()
        self.check_private(text)
        record = json.loads(text)
        self.assertEqual((record["format"], record["id"], record["label"], record["state"]),
                         ("spine-result-v1", key, "Shown name", "complete"))
        self.assertEqual(len(json.loads((root / "images.spine-study.json").read_text())["series"]), 2)
        layers = json.loads((root / "model.spine-model.json").read_text())["layers"]
        self.assertEqual([code for code, _ in layers[0]["parts"]], [41, 42])
        self.assertEqual({p: p.read_bytes() for p in before}, before)

        stamp = (root / "model.spine-model.json").stat().st_mtime_ns
        again = self.run_auto("segmentation")  # Would fail if anything ran again.
        self.assertEqual(self.names(again), ["find", "series", "images", "done"])
        self.assertEqual(again[-1], events[-1])
        self.assertEqual((root / "model.spine-model.json").stat().st_mtime_ns, stamp)

    def test_images_only_when_nothing_suits_3d(self):
        self.series("b", orientation=AXIAL)
        for _ in range(2):
            events = self.run_auto()
            self.assertIsNone(events[1]["chosen"])
            self.assertFalse(events[-1]["model"])
        root = self.results / events[-1]["id"]
        self.assertEqual({p.name for p in root.iterdir()}, {"images.spine-study.json", "result.json"})
        self.assertEqual(self.run_auto("good", "--series", "s1", status=1)[-1]["code"],
                         "no_suitable_series")

    def test_failures_keep_the_images_and_can_be_retried(self):
        self.series("a", orientation=SAGITTAL)
        for mode in ("memory", "segmentation", "surfaces"):
            events = self.run_auto(mode, status=1)
            self.assertEqual(events[-1], {"event": "error", "code": mode})
            (root,) = self.results.iterdir()
            self.assertEqual(json.loads((root / "result.json").read_text())["state"], "images")
            self.assertEqual([p.name for p in (root / "work").iterdir()], ["log.txt"])
        # The real segmentation script rejects the stand-in downloads.
        self.assertEqual(self.run_auto("real", status=1)[-1]["code"], "weights")
        weights = sorted(self.weights.iterdir())[0]
        weights.rename(self.root / "elsewhere")
        self.assertEqual(self.run_auto(status=1)[-1]["code"], "weights")
        (self.root / "elsewhere").rename(weights)
        self.assertTrue(self.run_auto()[-1]["model"])
        self.assertFalse((root / "work").exists())

    def test_inputs_without_usable_images(self):
        self.assertEqual(self.run_auto(status=1)[-1]["code"], "no_dicom")
        save(self.source / "sc", SecondaryCaptureImageStorage, StudyInstanceUID=self.study,
             SeriesInstanceUID=generate_uid())
        self.assertEqual(self.run_auto(status=1)[-1]["code"], "no_images")
        self.series("a", syntax=JPEG2000Lossless)
        events = self.run_auto(status=1)
        self.assertEqual(events[1]["items"][0]["reason"], "compressed")
        self.assertEqual(events[-1]["code"], "no_images")
        self.assertFalse(self.results.exists())
        self.results = self.source / "results"
        self.assertEqual(self.run_auto(status=1)[-1]["code"], "failed")
        self.assertFalse(self.results.exists())

    def test_termination_stops_children_and_keeps_images(self):
        self.series("a", orientation=SAGITTAL)
        job = subprocess.Popen(self.command("hang"), stdout=subprocess.PIPE, text=True)
        self.addCleanup(job.kill)
        marker = self.results / "pid"
        for _ in range(600):
            if marker.exists() and marker.read_text():
                break
            time.sleep(0.1)
        child = int(marker.read_text())
        job.send_signal(signal.SIGTERM)
        output, _ = job.communicate(timeout=20)
        self.assertEqual(job.returncode, 143)
        self.assertNotIn("error", output)
        for _ in range(50):  # The init process may need a moment to reap it.
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("A child survived.")
        (root,) = (p for p in self.results.iterdir() if p.is_dir())
        self.assertTrue((root / "images.spine-study.json").is_file())
        self.assertEqual([p.name for p in (root / "work").iterdir()], ["log.txt"])


if __name__ == "__main__":
    unittest.main()

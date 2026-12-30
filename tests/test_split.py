"""Synthetic-only tests. Run python -m unittest discover -s tests -p test_split.py."""

import base64
import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import (EnhancedMRImageStorage, ExplicitVRLittleEndian, ImplicitVRLittleEndian,
                         generate_uid)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import convert_dicom as converter
import split_enhanced as splitter

AXIAL, SAGITTAL = [1, 0, 0, 0, 1, 0], [0, 1, 0, 0, 0, -1]


def nested(**fields):
    item = Dataset()
    for key, value in fields.items():
        setattr(item, key, value)
    return [item]


class SplitTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "private-cd"
        self.folder.mkdir()
        (self.folder / "viewer.exe").write_bytes(b"MZ" + bytes(200))
        self.out = self.root / "slices"
        self.study = generate_uid()

    def write(self, name, frames, slopes=None, **kwargs):
        """Each frame is (orientation, position, first pixel value)."""
        meta = FileMetaDataset()
        meta.TransferSyntaxUID = ExplicitVRLittleEndian
        meta.MediaStorageSOPClassUID = EnhancedMRImageStorage
        meta.MediaStorageSOPInstanceUID = generate_uid()
        ds = FileDataset(self.folder / name, {}, file_meta=meta, preamble=bytes(128))
        ds.SOPClassUID, ds.SOPInstanceUID = EnhancedMRImageStorage, meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID, ds.SeriesInstanceUID = self.study, generate_uid()
        ds.PatientID, ds.PatientName, ds.PatientBirthDate = "private-id", "Secret^Name", "19700101"
        ds.SeriesNumber, ds.SeriesDescription, ds.Modality = 201, "private-text", "MR"
        ds.Rows, ds.Columns, ds.NumberOfFrames = 2, 3, len(frames)
        ds.SamplesPerPixel, ds.PhotometricInterpretation = 1, "MONOCHROME2"
        ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 12, 11, 0
        ds.SharedFunctionalGroupsSequence = nested(
            PixelMeasuresSequence=nested(PixelSpacing=[0.6, 0.7], SliceThickness=3))
        ds.PerFrameFunctionalGroupsSequence = []
        for index, (orientation, position, _) in enumerate(frames):
            slope = slopes[index] if slopes else 2
            ds.PerFrameFunctionalGroupsSequence += nested(
                PlaneOrientationSequence=nested(ImageOrientationPatient=orientation),
                PlanePositionSequence=nested(ImagePositionPatient=position),
                PixelValueTransformationSequence=nested(RescaleSlope=slope, RescaleIntercept=10),
                FrameVOILUTSequence=nested(WindowWidth=400, WindowCenter=210))
        ds.PixelData = b"".join(struct.pack("<6H", *range(v, v + 6)) for _, _, v in frames)
        for key, value in kwargs.items():
            setattr(ds, key, value)
        ds.save_as(self.folder / name, enforce_file_format=True)

    def run_cli(self, ok=False, output=None):
        log = io.StringIO()
        with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log):
            status = splitter.main([str(self.folder), str(output or self.out)])
        self.assertEqual(status, 0 if ok else 1, log.getvalue())
        for private in ("private-", "Secret", "19700101", self.study, str(self.root), "Traceback"):
            self.assertNotIn(private, log.getvalue())
        if not ok:
            self.assertFalse(self.out.exists())
        return log.getvalue()

    def test_stacks_convert_with_exact_pixels_and_no_identity(self):
        self.write("scan", [(AXIAL, [0, 0, 5], 0xE000 + 30), (SAGITTAL, [0, 0, 0], 50),
                            (AXIAL, [0, 0, 0], 10), (SAGITTAL, [4, 0, 0], 70)])
        before = (self.folder / "scan").read_bytes()
        self.assertIn("0201-stack2: 2 slices", self.run_cli(ok=True))
        self.assertEqual((self.folder / "scan").read_bytes(), before)
        files = sorted(self.out.rglob("*.dcm"))
        self.assertEqual([str(p.relative_to(self.out)) for p in files],
                         [f"0201-stack{s}/00{n}.dcm" for s in (1, 2) for n in (1, 2)])
        for path in files:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            data = path.read_bytes()
            for private in ("private-", "Secret", "19700101", self.study):
                self.assertNotIn(private.encode(), data)
        study = self.root / "test.spine-study.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(converter.main([str(self.out), str(study)]), 0)
        axial, sagittal = json.loads(study.read_text())["series"]
        self.assertEqual((axial["title"], sagittal["title"]), ("Axial", "Sagittal"))
        # Physical order, 12-bit words and the window in stored units.
        for series, values in ((axial, (10, 30)), (sagittal, (70, 50))):
            for image, value in zip(series["images"], values, strict=True):
                self.assertEqual(base64.b64decode(image["pixels"]),
                                 struct.pack("<6H", *range(value, value + 6)))
                self.assertEqual((image["width"], image["center"]), (200, 100))

    def test_rejects_unsupported_inputs_without_output(self):
        frames = [(AXIAL, [0, 0, 0], 1), (AXIAL, [0, 0, 5], 2)]
        for message, change in (
            ("Mixed patients", dict(PatientID="private-other")),
            ("patient ID", dict(PatientID="")),
            ("12 or 16 bits", dict(BitsStored=10, HighBit=9)),
            ("frame count", dict(NumberOfFrames=3)),
            ("Intensity scaling varies", dict(slopes=[1, 2])),
            ("Invalid intensity", dict(slopes=[0, 0])),
        ):
            with self.subTest(message):
                if message == "Mixed patients":
                    self.write("first", frames)
                self.write("scan", frames, **change)
                self.assertIn(message, self.run_cli())
                for path in self.folder.iterdir():
                    path.unlink()

        self.assertIn("No Enhanced MR", self.run_cli())
        # Only the header decides, so an unlisted transfer syntax stands in for compression.
        self.write("scan", frames)
        with patch.object(splitter, "ExplicitVRLittleEndian", ImplicitVRLittleEndian):
            self.assertIn("uncompressed", self.run_cli())
        (self.folder / "scan").unlink()
        self.write("echoes", [frames[0], frames[0]])
        self.assertIn("Repeated slice positions", self.run_cli())

    def test_destination_and_failed_write(self):
        self.write("scan", [(AXIAL, [0, 0, 0], 1), (AXIAL, [0, 0, 5], 2)])
        self.assertIn("outside the input", self.run_cli(output=self.folder / "slices"))
        self.assertIn("outside the application", self.run_cli(output=Path(__file__).parent / "x"))
        with patch.object(Dataset, "save_as", side_effect=OSError("private-path")):
            self.assertIn("Splitting failed", self.run_cli())
        self.run_cli(ok=True)
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(splitter.main([str(self.folder), str(self.out)]), 1)
        self.assertIn("already exists", log.getvalue())


if __name__ == "__main__":
    unittest.main()

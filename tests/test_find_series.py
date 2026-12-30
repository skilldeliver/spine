"""Synthetic-only tests. Run python -m unittest discover -s tests -p test_find_series.py."""

import contextlib
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import unittest.mock

from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import (EnhancedMRImageStorage, ExplicitVRLittleEndian, JPEG2000Lossless,
                         MediaStorageDirectoryStorage, MRImageStorage, RawDataStorage,
                         SecondaryCaptureImageStorage, generate_uid)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import convert_dicom as converter
import find_series as finder

AXIAL, SAGITTAL = [1, 0, 0, 0, 1, 0], [0, 1, 0, 0, 0, -1]


def save(path, kind=MRImageStorage, syntax=ExplicitVRLittleEndian, **fields):
    meta = FileMetaDataset()
    meta.TransferSyntaxUID, meta.MediaStorageSOPClassUID = syntax, kind
    meta.MediaStorageSOPInstanceUID = fields.pop("SOPInstanceUID", generate_uid())
    ds = FileDataset(path, {}, file_meta=meta, preamble=bytes(128))
    ds.SOPClassUID, ds.SOPInstanceUID = kind, meta.MediaStorageSOPInstanceUID
    ds.PatientID, ds.PatientName, ds.PatientBirthDate = "private-id", "Secret^Name", "19700101"
    ds.Modality, ds.StudyDate = "MR", "20200101"
    ds.Rows, ds.Columns, ds.SamplesPerPixel = 4, 4, 1
    ds.PhotometricInterpretation, ds.PixelRepresentation = "MONOCHROME2", 0
    ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 12, 11
    ds.PixelSpacing, ds.SliceThickness = [1, 1], 3
    for key, value in fields.items():
        setattr(ds, key, value)
    if syntax == JPEG2000Lossless:
        ds.PixelData = encapsulate([ds.PixelData])
    if "PixelData" in ds:
        ds["PixelData"].VR = "OW"
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(path, enforce_file_format=True)


def classic(folder, study, count=8, orientation=SAGITTAL, step=3.3, positions=None, **fields):
    """Write one classic series with a gradient, so every slice has contrast."""
    axis = converter.normal(orientation)
    series = generate_uid()
    for index in range(count):
        distance = positions[index] if positions else index * step
        save(folder / f"{index:03d}", StudyInstanceUID=study, SeriesInstanceUID=series,
             ImageOrientationPatient=orientation,
             ImagePositionPatient=[distance * value for value in axis],
             **{"PixelData": struct.pack("<16H", *range(index, index + 16)), **fields})


def enhanced(path, study, count=8, orientation=SAGITTAL, **fields):
    def nested(**values):
        item = Dataset()
        for key, value in values.items():
            setattr(item, key, value)
        return [item]

    axis = converter.normal(orientation)
    groups = []
    for index in range(count):
        groups += nested(
            PlaneOrientationSequence=nested(ImageOrientationPatient=orientation),
            PlanePositionSequence=nested(ImagePositionPatient=[index * 3.3 * v for v in axis]))
    shared = nested(PixelMeasuresSequence=nested(PixelSpacing=[1, 1], SliceThickness=3))
    save(path, EnhancedMRImageStorage, StudyInstanceUID=study, SeriesInstanceUID=generate_uid(),
         NumberOfFrames=count, SharedFunctionalGroupsSequence=shared,
         PerFrameFunctionalGroupsSequence=groups,
         PixelData=struct.pack(f"<{16 * count}H", *range(16 * count)), **fields)


class FinderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "private-cd"
        self.folder.mkdir()
        self.study = generate_uid()

    def find(self):
        series, found = finder.find(self.folder)
        self.assertTrue(found)
        text = json.dumps([s.public() for s in series])
        for private in ("private", "Secret", "1970", "2020", self.study, str(self.root)):
            self.assertNotIn(private, text)
        return series

    def test_mixed_cd_prefers_plain_sagittal_t2(self):
        classic(self.folder / "a", self.study, SeriesNumber=1, SeriesDescription="T1 private sag")
        classic(self.folder / "b", self.study, SeriesNumber=2, orientation=AXIAL,
                SeriesDescription="T2 private ax", count=20)
        classic(self.folder / "c", self.study, SeriesNumber=3, SeriesDescription="T2 SPAIR sag")
        enhanced(self.folder / "d", self.study, SeriesNumber=4,
                 ImageType=["ORIGINAL", "PRIMARY", "T2", "NONE"])
        classic(self.folder / "e", self.study, SeriesNumber=5, SeriesDescription="sag STIR", count=30)
        for name, kind in (("raw", RawDataStorage), ("sc", SecondaryCaptureImageStorage),
                           ("DICOMDIR", MediaStorageDirectoryStorage)):
            save(self.folder / name, kind, StudyInstanceUID=self.study, SeriesInstanceUID=generate_uid())
        (self.folder / "viewer.exe").write_bytes(b"MZ" + bytes(300))
        (self.folder / "broken").write_bytes(bytes(128) + b"DICM" + b"\xff" * 40)
        series = self.find()
        self.assertEqual([(s.id, s.plane, s.weighting, s.slices, s.reason) for s in series], [
            ("s1", "Sagittal", "T1", 8, None), ("s2", "Axial", "T2", 20, "not_sagittal"),
            ("s3", "Sagittal", "T2", 8, None), ("s4", "Sagittal", "T2", 8, None),
            ("s5", "Sagittal", "STIR", 30, None)])
        self.assertEqual(series[0].spacing, [1, 1, 3.3])
        self.assertEqual(finder.choose(series).id, "s4")
        self.assertEqual(finder.choose(series, "s1").id, "s1")
        self.assertIsNone(finder.choose(series, "s2"))
        self.assertIsNone(finder.choose(series, "s99"))

    def test_reasons(self):
        classic(self.folder / "1", self.study, SeriesNumber=1, count=3)
        classic(self.folder / "2", self.study, SeriesNumber=2,
                positions=[0, 3, 6, 9, 12, 15, 18, 25])
        classic(self.folder / "3", self.study, SeriesNumber=3, PhotometricInterpretation="MONOCHROME1")
        classic(self.folder / "4", self.study, SeriesNumber=4, syntax=JPEG2000Lossless)
        classic(self.folder / "5", self.study, SeriesNumber=5,
                ImageType=["ORIGINAL", "PRIMARY", "LOCALIZER"])
        classic(self.folder / "6", self.study, SeriesNumber=6,
                PixelRepresentation=1, PixelData=struct.pack("<16H", *[0x0FFF] * 16))
        enhanced(self.folder / "7", self.study, SeriesNumber=7, BitsStored=10, HighBit=9)
        series = self.find()
        self.assertEqual([s.reason for s in series],
                         ["too_few_slices", "irregular", "unsupported", "compressed",
                          "too_few_slices", "unsupported", "unsupported"])
        self.assertEqual([s.slices for s in series], [3] + [8] * 6)
        self.assertIsNone(finder.choose(series))

    def test_studies_stay_apart_and_numbering_ignores_paths(self):
        other = generate_uid()
        classic(self.folder / "a", other, SeriesDescription="T2 knee", StudyDate="20240101", count=12)
        classic(self.folder / "b", self.study, SeriesNumber=1, BodyPartExamined="LSPINE",
                SeriesDescription="T1", StudyDate="20190101")
        classic(self.folder / "c", self.study, SeriesNumber=2, orientation=AXIAL, count=5)
        before = self.find()
        chosen = finder.choose(before)
        # The spine wins over a newer study with more T2 slices elsewhere in the body.
        self.assertEqual([(s.id, s.study) for s in before], [("s1", 1), ("s2", 2), ("s3", 2)])
        self.assertEqual(chosen.id, "s2")
        staged = finder.stage(before, chosen, self.root / "slices")
        self.assertEqual(sorted(staged), ["s2", "s3"])
        for path in (self.root / "slices").rglob("*.dcm"):
            for private in (b"private", b"Secret", b"1970", b"2019", self.study.encode()):
                self.assertNotIn(private, path.read_bytes())
        study = self.root / "test.spine-study.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(converter.main([str(self.root / "slices"), str(study)]), 0)
        planes = [s["title"] for s in json.loads(study.read_text())["series"]]
        self.assertEqual(planes, ["Sagittal", "Axial"])

        key = finder.fingerprint(before, chosen)
        self.assertRegex(key, "^[0-9a-f]{16}$")
        (self.folder / "a").rename(self.folder / "z")
        (self.folder / "copy").write_bytes((self.folder / "b/000").read_bytes())
        after = self.find()
        self.assertEqual([s.public() for s in after], [s.public() for s in before])
        self.assertEqual(finder.fingerprint(after, finder.choose(after)), key)
        self.assertNotEqual(finder.fingerprint(after, None), key)

    def test_stacks_scaling_and_signed_pixels(self):
        # Two orientations in one classic series, scaled and stored as signed 14-bit words.
        for folder, orientation in (("a", SAGITTAL), ("b", AXIAL)):
            classic(self.folder / folder, self.study, orientation=orientation, SeriesNumber=1,
                    RescaleSlope=2, RescaleIntercept=10, WindowWidth=400, WindowCenter=210,
                    BitsStored=14, HighBit=13, PixelRepresentation=1)
        shared = generate_uid()
        for path in self.folder.rglob("*"):
            if path.is_file():
                ds = finder.dcmread(path)
                ds.SeriesInstanceUID = shared
                ds.save_as(path)
        series = self.find()
        self.assertEqual([(s.plane, s.slices, s.stack) for s in series],
                         [("Sagittal", 8, 0), ("Axial", 8, 1)])
        staged = finder.stage(series, finder.choose(series), self.root / "slices")
        ds = finder.dcmread(staged["s1"] / "0003.dcm")
        self.assertEqual((float(ds.WindowWidth), float(ds.WindowCenter)), (200, 100))
        self.assertEqual(ds.PixelData, struct.pack("<16H", *range(2, 18)))

    def test_stage_limits_keep_the_chosen_series(self):
        for number in range(1, 5):
            classic(self.folder / str(number), self.study, SeriesNumber=number,
                    SeriesDescription="T2" if number == 4 else "T1")
        series = self.find()
        with unittest.mock.patch.object(converter, "MAX_FILES", 17):
            staged = finder.stage(series, finder.choose(series), self.root / "slices")
        self.assertEqual(sorted(staged), ["s1", "s4"])

    def test_no_dicom_and_file_limit(self):
        (self.folder / "notes.txt").write_text("nothing here")
        self.assertEqual(finder.find(self.folder), ([], False))
        with unittest.mock.patch.object(finder, "MAX_FILES", 0), self.assertRaises(finder.TooMany):
            finder.find(self.folder)


if __name__ == "__main__":
    unittest.main()

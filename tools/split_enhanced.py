"""Split one trusted local Enhanced MR study into classic single-frame slices.

Usage: python tools/split_enhanced.py INPUT_DIR NEW_OUTPUT_DIR
Some scanners store a whole series in one multi-frame file. This writes one
folder per stack of parallel slices for convert_dicom.py and prepare.py.
Other files, such as a CD viewer, are ignored. The source is only read.
Names, IDs and dates are left out, but the images are still private.
"""

import logging
import math
import os
from pathlib import Path
import shutil
import sys
import warnings

import numpy as np
from pydicom import dcmread
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.multival import MultiValue
from pydicom.uid import (EnhancedMRImageStorage, ExplicitVRLittleEndian,
                         ImplicitVRLittleEndian, MRImageStorage, generate_uid)


if __package__:
    from .private_output import Rejected, destination, require
else:
    from private_output import Rejected, destination, require

MAX_FRAMES = 512  # The converter accepts no more images in one study.
MAX_TOTAL_BYTES = 512 * 1024**2
USAGE = "Usage: python tools/split_enhanced.py INPUT_DIR NEW_OUTPUT_DIR"


def enhanced_images(folder):
    """Find Enhanced MR files by content. CDs often use names without extensions."""
    require(folder.is_dir() and not folder.is_symlink(), "Choose a local directory.")
    images = []
    identities = set()
    total = frames = 0
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(132)[128:] != b"DICM":
                continue
        head = dcmread(path, specific_tags=["SOPClassUID", "NumberOfFrames"], stop_before_pixels=True)
        if head.get("SOPClassUID") != EnhancedMRImageStorage:
            continue
        require(head.file_meta.TransferSyntaxUID in (ExplicitVRLittleEndian, ImplicitVRLittleEndian),
                "Only uncompressed little-endian DICOM files are supported.")
        total += path.stat().st_size
        frames += int(head.NumberOfFrames)
        require(total <= MAX_TOTAL_BYTES and frames <= MAX_FRAMES,
                "Limit exceeded (512 images, 512 MiB total).")
        ds = dcmread(path)
        patient = tuple(str(ds.get(tag, "")) for tag in
                        ("PatientID", "IssuerOfPatientID", "PatientName", "PatientBirthDate"))
        require(patient[0].strip(), "A patient ID is required to check for mixed inputs.")
        identities.add((patient, ds.StudyInstanceUID))
        require(len(identities) == 1, "Mixed patients or studies.")
        images.append(ds)
    require(images, "No Enhanced MR images found.")
    return sorted(images, key=lambda ds: int(ds.SeriesNumber))


def stored_window(voi, slope, intercept):
    """Express the scanner's linear window in stored pixel units."""
    if voi is None or voi.get("VOILUTFunction", "LINEAR") != "LINEAR":
        return None
    values = []
    for tag in ("WindowWidth", "WindowCenter"):
        value = voi.get(tag)
        value = value[0] if isinstance(value, MultiValue) else value
        if value is None or not math.isfinite(float(value)):
            return None
        values.append(float(value))
    return max(1, values[0] / slope), (values[1] - intercept) / slope


def split(ds, study, frame_of_reference):
    """Return the slices of one multi-frame image, grouped by orientation."""
    require(ds.SamplesPerPixel == 1 and ds.PhotometricInterpretation == "MONOCHROME2"
            and ds.PixelRepresentation == 0 and ds.BitsAllocated == 16
            and ds.BitsStored in (12, 16) and ds.HighBit == ds.BitsStored - 1,
            "Expected unsigned MONOCHROME2 with 12 or 16 bits in 16-bit words.")
    count, size = int(ds.NumberOfFrames), ds.Rows * ds.Columns
    groups = ds.PerFrameFunctionalGroupsSequence
    require(count == len(groups) and len(ds.PixelData) == 2 * size * count,
            "Invalid pixel data or frame count.")
    # Drop unused high bits, which may contain embedded overlays.
    pixels = np.frombuffer(ds.PixelData, "<u2").reshape(count, size) & ((1 << ds.BitsStored) - 1)
    shared = ds.get("SharedFunctionalGroupsSequence") or [Dataset()]
    stacks = []
    scales = set()
    for frame, words in zip(groups, pixels, strict=True):
        def group(name):
            items = frame.get(name) or shared[0].get(name)
            return items[0] if items else None

        measures, value = group("PixelMeasuresSequence"), group("PixelValueTransformationSequence")
        slope = float(value.RescaleSlope) if value else 1.0
        intercept = float(value.RescaleIntercept) if value else 0.0
        require(math.isfinite(intercept) and math.isfinite(slope) and slope > 0,
                "Invalid intensity scaling.")
        scales.add((slope, intercept))
        orientation = group("PlaneOrientationSequence").ImageOrientationPatient
        position = group("PlanePositionSequence").ImagePositionPatient

        # Construct every field explicitly, so nothing else is carried over.
        item = Dataset()
        item.SOPClassUID, item.SOPInstanceUID = MRImageStorage, generate_uid()
        item.Modality, item.PatientID, item.PatientName = "MR", "LOCAL", ""
        item.StudyInstanceUID, item.FrameOfReferenceUID = study, frame_of_reference
        item.Rows, item.Columns, item.SamplesPerPixel = ds.Rows, ds.Columns, 1
        item.BitsAllocated, item.BitsStored, item.HighBit = 16, ds.BitsStored, ds.HighBit
        item.PixelRepresentation, item.PhotometricInterpretation = 0, "MONOCHROME2"
        item.PixelSpacing, item.SliceThickness = measures.PixelSpacing, measures.SliceThickness
        item.ImageOrientationPatient, item.ImagePositionPatient = orientation, position
        window = stored_window(group("FrameVOILUTSequence"), slope, intercept)
        if window:
            item.WindowWidth, item.WindowCenter = (f"{number:.4f}" for number in window)
        item.PixelData = words.tobytes()
        item["PixelData"].VR = "OW"

        for reference, items in stacks:
            if math.dist(reference, orientation) <= 1e-4:
                items.append(item)
                break
        else:
            stacks.append((orientation, [item]))
    # The slices keep stored values, which only compare within one scale.
    require(len(scales) == 1, "Intensity scaling varies within a series.")
    for _, items in stacks:
        positions = {tuple(map(float, item.ImagePositionPatient)) for item in items}
        require(len(positions) == len(items),
                "Repeated slice positions, such as several echoes, are unsupported.")
    return [items for _, items in stacks]


def save(folder, output):
    target = destination(output, source_folder=folder)
    study, references, folders = generate_uid(), {}, {}
    # Check and build everything before creating any output.
    for ds in enhanced_images(folder):
        frame = references.setdefault(ds.get("FrameOfReferenceUID"), generate_uid())
        stacks = split(ds, study, frame)
        for index, items in enumerate(stacks, 1):
            name = f"{int(ds.SeriesNumber):04d}" + (f"-stack{index}" if len(stacks) > 1 else "")
            require(name not in folders, "Repeated series number.")
            series = generate_uid()
            for number, item in enumerate(items, 1):
                item.SeriesInstanceUID, item.InstanceNumber = series, number
                item.file_meta = FileMetaDataset()
                item.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
                item.file_meta.MediaStorageSOPClassUID = item.SOPClassUID
                item.file_meta.MediaStorageSOPInstanceUID = item.SOPInstanceUID
            folders[name] = items
    previous = os.umask(0o077)
    try:
        target.mkdir()
        try:
            for name, items in folders.items():
                (target / name).mkdir()
                for number, item in enumerate(items, 1):
                    item.save_as(target / name / f"{number:03d}.dcm", enforce_file_format=True)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
    finally:
        os.umask(previous)
    return {name: len(items) for name, items in folders.items()}


def main(args):
    if len(args) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    # Parser diagnostics can quote the original record or path.
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = save(Path(args[0]), Path(args[1]))
    except Rejected as error:
        print(str(error), file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print("Splitting failed. Check file access and required Enhanced MR fields.", file=sys.stderr)
        return 1
    finally:
        logging.disable(previous)
    for name, count in result.items():
        print(f"{name}: {count} slices")
    print("Saved locally. Images may identify a person. Keep this folder private.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

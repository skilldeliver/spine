"""Find MR series in a trusted local folder and pick the best one for 3D.

The folder may hold several studies, a CD viewer or other files. Series get
neutral numbers. Names, dates, descriptions and paths never leave this module.
"""

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import re

import numpy as np
from pydicom import dcmread
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.multival import MultiValue
from pydicom.uid import (EnhancedMRImageStorage, ExplicitVRLittleEndian,
                         MediaStorageDirectoryStorage, MRImageStorage, generate_uid)


if __package__:
    from . import convert_dicom as dicom
    from .private_output import Rejected, require
    from .split_enhanced import split, stored_window
else:
    import convert_dicom as dicom
    from private_output import Rejected, require
    from split_enhanced import split, stored_window

MAX_FILES = 100_000
MIN_SLICES = 7
UNUSABLE = ("compressed", "unsupported", "irregular")  # Not even viewable as images.
TAGS = """
SOPClassUID SOPInstanceUID StudyInstanceUID SeriesInstanceUID SeriesNumber InstanceNumber
PatientID IssuerOfPatientID PatientName PatientBirthDate StudyDate StudyTime
ImageType SeriesDescription ProtocolName StudyDescription BodyPartExamined AcquisitionContrast
RepetitionTime EchoTime InversionTime NumberOfFrames
ImageOrientationPatient PixelSpacing SliceThickness
""".split()
SPINE = re.compile(r"spine|spinal|lumb|thorac|cervic|sacr|wirbel|column|rachis|"
                   r"(?<![a-z])([lbh]ws|[lbh]wk|[ctl]s|l-s|c-s|t-s)(?![a-z])")
ELSEWHERE = re.compile(r"brain|head|schaedel|schädel|kopf|knee|knie|hip|shoulder|schulter|"
                       r"abdom|liver|leber|pelvis|becken|prostat|cardi|heart|breast|mamma|wrist|ankle")


class TooMany(Rejected):
    """The folder exceeds a fixed limit."""


@dataclass
class Source:
    """One series on disk: a single Enhanced file or the files of a classic series."""
    study: tuple
    head: Dataset
    paths: list = field(default_factory=list)
    instances: list = field(default_factory=list)
    compressed: bool = False
    enhanced: bool = False


@dataclass
class Series:
    source: Source
    stack: int
    study: int
    plane: str
    weighting: str | None
    slices: int
    spacing: list | None
    reason: str | None
    size: int
    score: tuple
    id: str = ""

    def public(self):
        return dict(id=self.id, study=self.study, plane=self.plane, weighting=self.weighting,
                    slices=self.slices, spacing=self.spacing, suitable=self.reason is None,
                    reason=self.reason)


def read_headers(folder):
    """Group MR images by study and series. Return the sources and whether DICOM exists."""
    require(folder.is_dir() and not folder.is_symlink(), "Choose a local directory.")
    sources = {}
    seen = set()
    found = False
    for count, path in enumerate(sorted(folder.rglob("*")), 1):
        if count > MAX_FILES:
            raise TooMany("The folder contains too many files.")
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                if stream.read(132)[128:] != b"DICM":
                    continue
            head = dcmread(path, specific_tags=TAGS, stop_before_pixels=True)
            kind = head.file_meta.MediaStorageSOPClassUID
            found |= kind != MediaStorageDirectoryStorage
            if kind not in (MRImageStorage, EnhancedMRImageStorage):
                continue
            instance = str(head.SOPInstanceUID)
            if instance in seen:  # The same image copied twice.
                continue
            study = tuple(str(head.get(tag, "")) for tag in
                          ("StudyInstanceUID", "PatientID", "IssuerOfPatientID", "PatientName",
                           "PatientBirthDate"))
            compressed = head.file_meta.TransferSyntaxUID not in dicom.SYNTAXES
            enhanced = kind == EnhancedMRImageStorage
            key = (study, str(head.SeriesInstanceUID), compressed, instance if enhanced else None)
        except Exception:  # Skip damaged files. One bad file must not hide a good series.
            continue
        seen.add(instance)
        source = sources.setdefault(key, Source(study, head, compressed=compressed, enhanced=enhanced))
        source.paths.append(path)
        source.instances.append(f"{instance} {path.stat().st_size}")
    return list(sources.values()), found


def classic_slice(ds):
    """Copy only the fields that the converters need. Return the scale separately."""
    require(ds.SamplesPerPixel == 1 and ds.PhotometricInterpretation == "MONOCHROME2"
            and ds.BitsAllocated == 16 and 8 <= ds.BitsStored <= 16
            and ds.HighBit == ds.BitsStored - 1 and int(ds.get("NumberOfFrames", 1)) == 1
            and ds.get("PresentationLUTShape", "IDENTITY") == "IDENTITY"
            and not any(tag in ds for tag in ("ModalityLUTSequence", "PresentationLUTSequence",
                                              "VOILUTSequence")),
            "Unsupported pixel format.")
    require(len(ds.PixelData) == 2 * ds.Rows * ds.Columns, "Invalid pixel data.")
    # Unused high bits may contain embedded overlays.
    words = np.frombuffer(ds.PixelData, "<u2") & ((1 << ds.BitsStored) - 1)
    if ds.PixelRepresentation:  # Some scanners declare signed words but store none below zero.
        require(words.max() < 1 << (ds.BitsStored - 1), "Negative pixel values are unsupported.")
    slope, intercept = float(ds.get("RescaleSlope", 1)), float(ds.get("RescaleIntercept", 0))
    require(math.isfinite(slope) and slope > 0 and math.isfinite(intercept), "Invalid scaling.")
    item = Dataset()
    item.SOPClassUID, item.SOPInstanceUID = MRImageStorage, generate_uid()
    item.Modality, item.PatientID, item.PatientName = "MR", "LOCAL", ""
    item.Rows, item.Columns, item.SamplesPerPixel = ds.Rows, ds.Columns, 1
    item.BitsAllocated, item.BitsStored, item.HighBit = 16, 16, 15
    item.PixelRepresentation, item.PhotometricInterpretation = 0, "MONOCHROME2"
    item.PixelSpacing, item.SliceThickness = ds.PixelSpacing, ds.SliceThickness
    item.ImageOrientationPatient = ds.ImageOrientationPatient
    item.ImagePositionPatient = ds.ImagePositionPatient
    low, high = int(words.min()), int(words.max())
    window = stored_window(ds, slope, intercept) or (high - low + 1, (high + low + 1) / 2)
    item.WindowWidth, item.WindowCenter = (f"{number:.4f}" for number in window)
    item.PixelData = words.astype("<u2").tobytes()
    item["PixelData"].VR = "OW"
    return item, (slope, intercept)


def load_stacks(source):
    """Return rebuilt classic slices, one list for each stack of parallel slices."""
    if source.enhanced:
        stacks = split(dcmread(source.paths[0]), generate_uid(), generate_uid())
    else:
        found = []
        scales = {}
        for path in source.paths:
            ds = dcmread(path)
            item, scale = classic_slice(ds)
            part = (str(ds.get("EchoNumbers", "")), str(ds.get("TemporalPositionIdentifier", "")))
            for index, (key, orientation, items) in enumerate(found):
                if key == part and math.dist(orientation, item.ImageOrientationPatient) <= 1e-4:
                    items.append(item)
                    scales[index].add(scale)
                    break
            else:
                scales[len(found)] = {scale}
                found.append((part, item.ImageOrientationPatient, [item]))
        # Stored values only compare within one scale.
        require(all(len(values) == 1 for values in scales.values()), "Scaling varies.")
        stacks = [items for _, _, items in found]
    for items in stacks:
        for item in items:
            item.file_meta = FileMetaDataset()
            item.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
            item.file_meta.MediaStorageSOPClassUID = item.SOPClassUID
            item.file_meta.MediaStorageSOPInstanceUID = item.SOPInstanceUID
    return stacks


def texts(head):
    values = [head.get(tag) for tag in ("SeriesDescription", "ProtocolName")]
    return " ".join(str(value) for value in values if value).lower()


def image_types(head):
    value = head.get("ImageType") or []
    return [str(v).upper() for v in (value if isinstance(value, MultiValue) else [value])]


def weighting(head):
    text = texts(head)
    kinds = [*image_types(head)[2:], str(head.get("AcquisitionContrast") or "").upper()]
    if re.search(r"(?<![a-z])(stir|tirm)", text) or "STIR" in kinds:
        return "STIR"
    named = re.findall(r"(?<![a-z0-9])t([12])(?![0-9*])", text)
    if len(set(named)) == 1:
        return "T" + named[0]
    for kind in ("T1", "T2"):
        if kind in kinds:
            return kind
    try:
        repetition, echo = float(head.RepetitionTime), float(head.EchoTime)
    except (AttributeError, TypeError, ValueError):
        return None
    if repetition >= 1500 and echo >= 70:
        return "T2"
    return "T1" if 0 < repetition <= 1000 and echo <= 30 else None


def rank(head, kind, slices, height):
    """Higher tuples suit the segmentation better."""
    text = texts(head)
    region = " ".join([text, *(str(head.get(tag) or "").lower() for tag in
                               ("StudyDescription", "BodyPartExamined"))])
    place = 2 if SPINE.search(region) else 0 if ELSEWHERE.search(region) else 1
    types = image_types(head)
    plain = not re.search(r"spair|spir|fat|dixon|(?<![a-z])fs(?![a-z])|water", text)
    return (place, {"T2": 3, "T1": 2}.get(kind, 1), "DERIVED" not in types, plain,
            slices >= 11, min(height, 250), slices)


def judge(items):
    """Check a stack with the converter's own rules. Return the reason and its geometry."""
    first = items[0]
    plane = dicom.plane(dicom.normal(dicom.numbers(first.ImageOrientationPatient, 6)))
    spacing = [*dicom.numbers(first.PixelSpacing, 2), float(first.SliceThickness)]
    size = sum(len(item.PixelData) + 4096 for item in items)
    try:
        require(len(items) <= dicom.MAX_FILES and size <= dicom.MAX_TOTAL_BYTES
                and size / len(items) <= dicom.MAX_FILE_BYTES, "Limit exceeded.")
        slices = [dicom.decode(item) for item in items]
    except Exception:
        return "unsupported", plane, spacing, size
    try:
        dicom.assemble(1, slices)
    except Rejected:
        return "irregular", plane, spacing, size
    if len(slices) > 1:
        steps = np.diff([position for position, _ in slices], axis=0)
        spacing[2] = float(np.linalg.norm(steps.mean(axis=0)))
        # The same tolerance as the volume preparation, which is stricter than the viewer.
        if not np.allclose(steps, steps.mean(axis=0), rtol=0, atol=0.005):
            return "irregular", plane, spacing, size
    if len(slices) < MIN_SLICES:
        return "too_few_slices", plane, spacing, size
    return None if plane == "Sagittal" else "not_sagittal", plane, spacing, size


def unreadable(source, reason):
    """Describe a series from its header when its pixels cannot be used."""
    head = source.head
    count = int(head.get("NumberOfFrames") or 1) if source.enhanced else len(source.paths)
    try:
        plane = dicom.plane(dicom.normal(dicom.numbers(head.ImageOrientationPatient, 6)))
        spacing = [*dicom.numbers(head.PixelSpacing, 2), float(head.SliceThickness)]
    except Exception:
        plane, spacing = "Oblique", None
    return reason, plane, spacing, count


def find(folder):
    """Return (series, found DICOM). Numbering depends only on the images, not on paths."""
    sources, found = read_headers(folder)

    def newest(study):
        dates = [str(s.head.get("StudyDate") or "") + str(s.head.get("StudyTime") or "")
                 for s in sources if s.study == study]
        return max(dates)

    studies = sorted({source.study for source in sources})
    studies.sort(key=newest, reverse=True)

    def order(source):
        number = source.head.get("SeriesNumber")
        return (studies.index(source.study), int(number) if number is not None else 0,
                str(source.head.SeriesInstanceUID), min(source.instances))

    result = []
    for source in sorted(sources, key=order):
        study, kind = studies.index(source.study) + 1, weighting(source.head)

        def add(stack, reason, plane, spacing, slices, size=0, height=0):
            if reason is None and "LOCALIZER" in image_types(source.head):
                reason = "too_few_slices"
            result.append(Series(source, stack, study, plane, kind, slices, spacing, reason, size,
                                 rank(source.head, kind, slices, height)))

        if source.compressed:
            reason, plane, spacing, slices = unreadable(source, "compressed")
            add(0, reason, plane, spacing, slices)
            continue
        try:
            judged = [(items, judge(items)) for items in load_stacks(source)]
        except Exception as error:
            repeated = isinstance(error, Rejected) and "Repeated slice" in str(error)
            reason, plane, spacing, slices = unreadable(
                source, "irregular" if repeated else "unsupported")
            add(0, reason, plane, spacing, slices)
            continue
        for index, (items, (reason, plane, spacing, size)) in enumerate(judged):
            add(index, reason, plane, spacing, len(items), size, items[0].Rows * spacing[0])
    for index, series in enumerate(result, 1):
        series.id = f"s{index}"
        if series.spacing:
            series.spacing = [round(value, 4) for value in series.spacing]
    return result, found


def choose(series, wanted=None):
    """Return the requested or best series for 3D, or None. Ties go to the newest study."""
    suitable = [s for s in series if s.reason is None and wanted in (None, s.id)]
    return max(suitable, key=lambda s: s.score, default=None)


def fingerprint(series, chosen):
    """Identify this input and choice without storing anything about the source."""
    lines = sorted({line for s in series for line in s.source.instances})
    lines.append(chosen.id if chosen else "images")
    return hashlib.sha256("\n".join(["spine-auto-1", *lines]).encode()).hexdigest()[:16]


def stage(series, chosen, target):
    """Write one study as classic slices within the converter limits. Return the used IDs."""
    usable = [s for s in series if s.reason not in UNUSABLE]
    if chosen is None:
        counts = {}
        for s in usable:
            counts[s.study] = counts.get(s.study, 0) + s.slices
        require(counts, "No usable images.")
        study = max(counts, key=lambda number: (counts[number], -number))
    else:
        study = chosen.study
    files = size = 0
    selected = []
    candidates = sorted((s for s in usable if s.study == study), key=lambda s: s is not chosen)
    for s in candidates:  # The chosen series comes first, so it always fits.
        if (files + s.slices <= dicom.MAX_FILES and size + s.size <= dicom.MAX_TOTAL_BYTES
                and len(selected) < dicom.MAX_SERIES):
            files, size = files + s.slices, size + s.size
            selected.append(s)
    target.mkdir()
    study_uid, frame = generate_uid(), generate_uid()
    for source in {id(s.source): s.source for s in selected}.values():
        stacks = load_stacks(source)
        for s in (s for s in selected if s.source is source):
            folder = target / f"{int(s.id[1:]):05d}"  # The converter reads folders by name.
            folder.mkdir()
            uid = generate_uid()
            for number, item in enumerate(stacks[s.stack], 1):
                item.StudyInstanceUID, item.SeriesInstanceUID = study_uid, uid
                item.FrameOfReferenceUID, item.InstanceNumber = frame, number
                item.save_as(folder / f"{number:04d}.dcm", enforce_file_format=True)
    return {s.id: target / f"{int(s.id[1:]):05d}" for s in selected}

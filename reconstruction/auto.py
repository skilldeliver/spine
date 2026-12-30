"""Turn a folder of MR images into viewer files. Started by the local server.

Usage: python reconstruction/auto.py --source DIR --results DIR --weights DIR
           [--series ID] [--label TEXT]
Standard output carries JSON lines with fixed codes only. Tool output goes to a
private log. The source folder is only read.
"""

import argparse
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

from workspace import check

import convert_dicom as dicom
import find_series as finder

HERE = Path(__file__).resolve().parent
IMAGES, MODEL, LABELS = "images.spine-study.json", "model.spine-model.json", "labels.nii.gz"
WEIGHTS = [f"Dataset10{n}_TotalSpineSeg_step{n}_r20260730.zip" for n in (1, 2)]
# Files that appear while the two networks run, with the share of the step then complete.
MILESTONES = (("step1_raw", 0.35), ("step1_output", 0.4), ("step2_input", 0.5), ("step2_raw", 0.9))


class Failure(Exception):
    """Carries one of the fixed error codes."""


class Cancelled(BaseException):
    """Raised by the signal handler. Not an Exception, so no library can swallow it."""


def cancel(signum, frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise Cancelled


def run_tool(script, *args, log, poll=None):
    """Run one pipeline script in its own process group and return its exit code."""
    command = [sys.executable, "-W", "ignore", str(HERE / script), *map(str, args)]
    child = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True
    )
    try:
        while True:
            try:
                return child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                if poll:
                    poll()
    finally:
        # Also stops workers that outlive a failed or cancelled parent.
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()


def prepare(series, work, log):
    volume = work / "scan.nii.gz"
    if run_tool("prepare.py", series, volume, log=log):
        raise Failure("failed")
    return volume


def segment(volume, weights, work, log, progress):
    run = work / "prediction"
    done = 0.0

    def poll():
        nonlocal done
        for folder, share in MILESTONES:
            if share > done and any((run / "prediction" / folder).glob("*.nii.gz")):
                done = share
                progress(share)

    status = run_tool(
        "segment.py", "--weights", weights, "--input", volume, run, log=log, poll=poll
    )
    labels = run / "step2_output.nii.gz"
    if status in (-signal.SIGKILL, 128 + signal.SIGKILL):
        raise Failure("memory")
    if status or not labels.is_file():
        # segment.py checks the digests of both downloads before it starts.
        damaged = b"Unexpected model archive" in (work / "log.txt").read_bytes()[-4096:]
        raise Failure("weights" if damaged else "segmentation")
    return labels


def surfaces(labels, work, log):
    run = work / "surfaces"
    if run_tool("surfaces.py", "--smooth", labels, run, log=log):
        raise Failure("surfaces")
    return run / "model-smooth.spine-model.json"


def read_result(root):
    """Return a finished earlier result, or None if there is anything left to do."""
    try:
        record = json.loads((root / "result.json").read_text())
        check(record["format"] == "spine-result-v1" and record["id"] == root.name, "Stale result.")
        if not (root / IMAGES).is_file():
            return None
        if record["chosen"] is None or (
            record["state"] == "complete" and (root / MODEL).is_file()
        ):
            return record
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def write_result(root, record):
    temporary = root / "result.json.new"
    temporary.write_text(json.dumps(record))
    temporary.replace(root / "result.json")


def clear(work, keep_log=False):
    """Each segmentation run holds 2 GB of extracted networks. Keep at most the log."""
    for path in work.iterdir() if work.is_dir() else ():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        elif not (keep_log and path.name == "log.txt"):
            path.unlink(missing_ok=True)
    if not keep_log:
        shutil.rmtree(work, ignore_errors=True)


def reconstruct(args, emit):
    def step(name):
        emit(event="step", step=name)

    step("find")
    source, results = args.source.resolve(strict=True), args.results.resolve()
    check(results != source and source not in results.parents, "Keep results outside the source.")
    try:
        series, found = finder.find(source)
    except finder.TooMany:
        raise Failure("limits") from None
    if not found:
        raise Failure("no_dicom")
    chosen = finder.choose(series, args.series)
    listing = [s.public() for s in series]
    emit(event="series", items=listing, chosen=chosen.id if chosen else None)
    if args.series and chosen is None:
        raise Failure("no_suitable_series")
    if all(s.reason in finder.UNUSABLE for s in series):
        raise Failure("no_images")

    results.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = results / finder.fingerprint(series, chosen)
    earlier = read_result(root)
    if earlier:
        emit(event="images", id=root.name)
        emit(event="done", id=root.name, model=earlier["chosen"] is not None)
        return
    if root.exists():  # An unfinished run. Everything in it can be rebuilt.
        shutil.rmtree(root)
    work = root / "work"
    finished = False
    work.mkdir(mode=0o700, parents=True)
    try:
        with (work / "log.txt").open("ab", buffering=0) as log:
            step("images")
            folders = finder.stage(series, chosen, work / "slices")
            dicom.save(work / "slices", root / IMAGES)
            record = dict(
                format="spine-result-v1",
                id=root.name,
                created=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                label=args.label[:200],
                series=listing,
                chosen=chosen.id if chosen else None,
                state="images",
            )
            write_result(root, record)
            emit(event="images", id=root.name)
            if chosen:
                if not all((args.weights / name).is_file() for name in WEIGHTS):
                    raise Failure("weights")
                step("prepare")
                volume = prepare(folders[chosen.id], work, log)
                step("segment")
                labels = segment(
                    volume,
                    args.weights.resolve(),
                    work,
                    log,
                    lambda value: emit(event="progress", value=value),
                )
                step("surfaces")
                model = surfaces(labels, work, log)
                labels.replace(root / LABELS)
                model.replace(root / MODEL)
                write_result(root, {**record, "state": "complete"})
        finished = True
        emit(event="done", id=root.name, model=bool(chosen))
    finally:
        if (root / "result.json").is_file():
            clear(work, keep_log=not finished)
        else:  # Nothing useful to show yet.
            shutil.rmtree(root, ignore_errors=True)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True, help="Folder with MR images")
    cli.add_argument("--results", type=Path, required=True, help="Private folder for results")
    cli.add_argument("--weights", type=Path, required=True, help="Folder with both release ZIPs")
    cli.add_argument("--series", help="Series number from an earlier run, such as s2")
    cli.add_argument("--label", default="", help="Private display name for the result")
    args = cli.parse_args(argv)
    if args.series and not re.fullmatch(r"s[1-9][0-9]{0,5}", args.series):
        cli.error("Invalid series number.")
    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    os.umask(0o077)
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    # Reserve the real output for events. Library messages can quote paths or records.
    events = os.fdopen(os.dup(1), "w", encoding="ascii")
    quiet = os.open(os.devnull, os.O_WRONLY)
    os.dup2(quiet, 1)
    os.dup2(quiet, 2)

    def emit(**event):
        print(json.dumps(event), file=events, flush=True)

    try:
        reconstruct(args, emit)
    except Failure as error:
        emit(event="error", code=str(error))
        return 1
    except Cancelled:
        return 128 + signal.SIGTERM
    except MemoryError:
        emit(event="error", code="memory")
        return 1
    except Exception:
        emit(event="error", code="failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

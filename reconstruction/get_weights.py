"""Download the two pinned TotalSpineSeg models once and verify them.

Usage: python reconstruction/get_weights.py WEIGHTS_DIR
Needs about 2 GB. This is the only step that uses the network.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

from segment import HASHES, RELEASE
from workspace import Rejected, check

SOURCE = "https://github.com/neuropoly/totalspineseg/releases/download"


def matches(path, digest):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for step, digest in enumerate(HASHES, 1):
        name = f"Dataset10{step}_TotalSpineSeg_step{step}_{RELEASE}.zip"
        target = folder / name
        if target.exists():
            check(matches(target, digest), f"{name} is damaged. Move it away and try again.")
            print(f"{name}: already here", flush=True)
            continue
        partial = folder / (name + ".part")
        with urllib.request.urlopen(f"{SOURCE}/{RELEASE}/{name}", timeout=60) as response:
            size = int(response.headers.get("Content-Length") or 0)
            done = shown = 0
            with partial.open("wb") as output:
                while block := response.read(1024**2):
                    output.write(block)
                    done += len(block)
                    if size and done * 10 // size > shown:
                        shown = done * 10 // size
                        print(f"{name}: {shown * 10}%", flush=True)
        if not matches(partial, digest):
            partial.unlink()
            raise Rejected("Unexpected model archive. Check the connection and try again.")
        partial.rename(target)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python reconstruction/get_weights.py WEIGHTS_DIR")
    try:
        fetch(Path(sys.argv[1]))
    except Rejected as error:
        sys.exit(str(error))
    except OSError:
        sys.exit("Download failed. Check the connection, free space and folder permissions.")
    print("Both models are ready.")

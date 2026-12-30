"""Run the two-stage TotalSpineSeg pipeline locally on one trusted 3D MR volume."""

import argparse
import hashlib
import multiprocessing
import os
import shutil
import sys
import zipfile
from contextlib import ExitStack, contextmanager
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from workspace import Rejected, check, configure, new_run

RELEASE = "r20260730"
# SHA-256 digests of the two published neuropoly/totalspineseg release assets.
HASHES = (
    "781f81e8c94feccd3cef17d819ba5c293b506e9b1f2b106fc5e31b9dd85887b0",
    "494c640ab8cb25475bd0fc4338c0931d37079af9dd19403879335c3908c06b46",
)


@contextmanager
def verified_weights(weights):
    """Verify both downloads before starting a run. Extract from the same open files."""
    check(weights.is_dir(), "Choose a weights folder containing both TotalSpineSeg ZIPs.")
    archives = []
    with ExitStack() as stack:
        for step, digest in enumerate(HASHES, 1):
            dataset = f"Dataset10{step}_TotalSpineSeg_step{step}"
            archive = weights / f"{dataset}_{RELEASE}.zip"
            check(archive.is_file(), f"Missing stage {step} weights. Check the release ZIP names.")
            stream = stack.enter_context(archive.open("rb"))
            check(
                hashlib.file_digest(stream, "sha256").hexdigest() == digest,
                "Unexpected model archive. Check the release and the download.",
            )
            stream.seek(0)
            archives.append((dataset, stream))
        yield archives


def install(archives, root):
    """Extract only the three inference inputs from each pinned archive."""
    for dataset, stream in archives:
        prefix = dataset + "/nnUNetTrainerDAExtGPU__nnUNetPlans__3d_fullres"
        folder = root / "reference/nnUNet/results" / prefix
        with zipfile.ZipFile(stream) as z:
            for name in ("dataset.json", "plans.json", "fold_0/checkpoint_best.pth"):
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(f"{prefix}/{name}") as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst)


def frame_transform(affine, axes=None):
    """Use the native affine unless an explicitly reviewed index frame is supplied."""
    import nibabel as nib
    import numpy as np

    size = nib.affines.voxel_sizes(affine)
    check(np.isfinite(affine).all() and np.all(size > 0), "Invalid image geometry.")
    basis = affine[:3, :3] / size
    check(np.allclose(basis.T @ basis, np.eye(3), atol=2e-5), "Unsupported shear.")
    model = affine.copy()
    if axes is not None:
        check(
            len(axes) == 3
            and all(sum(c in pair for c in axes) == 1 for pair in ("LR", "PA", "IS")),
            "Invalid model axes.",
        )
        model = np.eye(4)
        for column, (row, sign) in enumerate(nib.orientations.axcodes2ornt(tuple(axes))):
            model[:3, column] = np.eye(3)[:, int(row)] * sign * size[column]
    back = affine @ np.linalg.inv(model)
    check(
        np.allclose(back[:3, :3].T @ back[:3, :3], np.eye(3), atol=2e-5)
        and np.linalg.det(back[:3, :3]) > 0.999,
        "Unexpected reflection or shear.",
    )
    return model, back


def prepare_input(source, axes):
    import nibabel as nib
    import numpy as np

    check(
        source.is_file() and source.name.endswith((".nii", ".nii.gz")),
        "Choose a single-file NIfTI volume.",
    )
    try:
        image = nib.load(source)
    except (nib.filebasedimages.ImageFileError, OSError):
        raise Rejected("Cannot read the input NIfTI volume.") from None
    check(
        len(image.shape) == 3
        and min(image.shape) >= 2
        and max(image.shape) <= 2048
        and np.prod(image.shape) <= 128 * 1024**2,
        "Unsupported input dimensions.",
    )
    check(image.header.get_xyzt_units()[0] == "mm", "NIfTI spatial units must be millimetres.")
    model, back = frame_transform(image.affine, axes)
    voxels = image.get_fdata(dtype=np.float32)
    check(np.isfinite(voxels).all() and voxels.max() > voxels.min(), "Invalid intensity volume.")
    # Keep only pixels and geometry. Do not copy descriptions or extensions.
    volume = nib.Nifti1Image(voxels, model)
    volume.header.set_xyzt_units("mm")
    return volume, back


def restore(root, back):
    """Return each model grid to scanner RAS without interpolating the predictions."""
    import nibabel as nib
    import numpy as np

    for folder in ("step1_raw", "step1_cord", "step1_canal", "step2_output"):
        path = root / "prediction" / folder / "input.nii.gz"
        volume = nib.load(path)
        mapped = back @ volume.affine
        data = np.asarray(volume.dataobj)
        check(data.ndim == 3 and np.isfinite(data).all(), "Unexpected prediction.")
        check(
            np.isfinite(mapped).all() and np.linalg.matrix_rank(mapped) == 4,
            "Invalid prediction grid.",
        )
        if folder == "step2_output":
            valid = {0, 1, 2, *range(11, 51), *range(63, 101)}
            codes = set(np.unique(data))
            check(
                codes <= valid and codes.intersection(range(11, 51)),
                "No usable vertebrae or unknown labels. Inspect the intermediate results.",
            )
            data = data.astype("uint8")
        result = nib.Nifti1Image(data, mapped)
        result.header.set_xyzt_units("mm")
        nib.save(result, root / f"{folder}.nii.gz")


def predict(root):
    import torch
    from bounded import enable
    from totalspineseg.inference import inference

    # TotalSpineSeg starts workers after PyTorch has created threads. Forking then can deadlock.
    multiprocessing.set_start_method("spawn", force=True)
    torch.set_num_threads(6)
    torch.set_num_interop_threads(1)
    original = enable()
    try:
        inference(
            input_path=root / "input.nii.gz",
            output_path=root / "prediction",
            data_path=root / "reference",
            default_release=RELEASE,
            device=torch.device("cpu"),
            output_iso=True,
            max_workers=1,
            max_workers_nnunet=1,
            keep_only=[
                "step1_raw",
                "step1_output",
                "step1_cord",
                "step1_canal",
                "step1_levels",
                "step2_input",
                "step2_raw",
                "step2_output",
            ],
            quiet=True,
        )
    finally:
        torch.nn.Conv3d.forward = original


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, help="NIfTI scan in millimetres")
    source.add_argument(
        "--self-test", action="store_true", help="Test both networks on synthetic inputs"
    )
    cli.add_argument(
        "--weights", type=Path, required=True, help="Folder containing both release ZIPs"
    )
    cli.add_argument(
        "--model-axes", help="Reviewed orientation of the three voxel axes for inference only"
    )
    cli.add_argument("output", type=Path, help="New directory outside version control")
    args = cli.parse_args()
    if args.model_axes and args.self_test:
        cli.error("--model-axes requires --input")
    os.umask(0o077)
    try:
        installed = version("totalspineseg")
    except PackageNotFoundError:
        sys.exit("Install reconstruction/requirements.txt in the active environment.")
    check(installed == RELEASE[1:], "Install the pinned TotalSpineSeg version.")
    configure(args.output.resolve())
    if args.input:
        import nibabel as nib

        volume, back = prepare_input(args.input, args.model_axes)
    with verified_weights(args.weights) as archives:
        root = new_run(args.output)
        if args.input:
            nib.save(volume, root / "input.nii.gz")
            del volume
        install(archives, root)
    os.chdir(root)
    if args.self_test:
        from auglab.add_trainer import add_trainer
        from check_inference import run

        add_trainer("nnUNetTrainerDAExt")
        run(root)
        print("Both networks passed the synthetic inference check.")
    else:
        predict(root)
        restore(root, back)
        print("Review step2_output.nii.gz against the source volume. Keep the entire run private.")


if __name__ == "__main__":
    try:
        main()
    except Rejected as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Job failed. Check dependencies, input, available memory and output permissions.")

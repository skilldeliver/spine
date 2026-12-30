# From MRI slices to a 3D spine

[Back to Spine](../README.md) · [DICOM preparation](prepare.py) · [AI segmentation](segment.py) · [Surface reconstruction](surfaces.py) · [Tests](test_pipeline.py)

Turn one MRI series into a `.spine-model.json` file you can open in Spine. Two passes of [TotalSpineSeg](https://github.com/neuropoly/totalspineseg) label the anatomy on your CPU. The browser displays the resulting surfaces without running the neural networks.

To run all of this from the browser, see [Reconstruct from the browser](../README.md#reconstruct-from-the-browser). The steps below run each part by hand.

After [setup](#set-up-the-optional-tools), start with the files you have.

| Input | First step | Model downloads |
| --- | --- | --- |
| One DICOM series | [Prepare the slices](#prepare-one-series) | Both ZIPs |
| A 3D NIfTI scan | [Run segmentation](#run-both-segmentation-stages) | Both ZIPs |
| Two-stage TotalSpineSeg labels | [Build the surfaces](#build-the-surfaces) | None |

> **Use trusted inputs and keep the whole run private.** NIfTI files, labels, PLY surfaces, transforms, logs and JSON exports can reveal personal information. The scripts do not anonymize medical data. Use a private, unsynced working directory outside all Git checkouts. Never attach real outputs to a public report.

<details>
<summary>How the pipeline works and which libraries it uses</summary>

| Stage | What the code does | Implementation |
| --- | --- | --- |
| 1. Prepare | Sort slices by physical position, check spacing and convert DICOM LPS coordinates to NIfTI RAS. | [prepare.py](prepare.py) · [pydicom](https://github.com/pydicom/pydicom) · [NiBabel](https://github.com/nipy/nibabel) |
| 2. Segment | Run both networks on the CPU and map the predictions back to scanner coordinates. | [segment.py](segment.py) · [nnU-Net v2](https://github.com/MIC-DKFZ/nnUNet) · [PyTorch](https://github.com/pytorch/pytorch) |
| 3. Manage memory | Split large 3D convolutions along their output depth while retaining the input context required by each slab. | [bounded.py](bounded.py) · [network check](check_inference.py) |
| 4. Extract surfaces | Use Marching Cubes per label, keep raw masters and evaluate smoothed or simplified copies. | [surfaces.py](surfaces.py) · [scikit-image](https://github.com/scikit-image/scikit-image) · [Trimesh](https://github.com/mikedh/trimesh) · [fast-simplification](https://github.com/pyvista/fast-simplification) |
| 5. Check and display | Inspect topology, surface distances and contacts before viewing the local model. | [MeshLib](https://github.com/MeshInspector/MeshLib) · [importer](../web/import.js) · [WebGL renderer](../web/model-gpu.js) |

</details>

## Set up the optional tools

Start in the repository root using a POSIX shell and Python 3.13. Create a private folder outside Git for your inputs and outputs. The examples use `../private`. Choose a new output path for each run.

```sh
python3.13 -m venv ../spine-reconstruction-env
. ../spine-reconstruction-env/bin/activate
python -m pip install -r reconstruction/requirements.txt
```

Use a dedicated environment. The upstream trainer installer writes a trainer module into the environment's nnU-Net package. The [requirements](requirements.txt) pin the direct dependencies used for the CPU workflow. Package availability varies by platform.

### Or use Docker

The [Dockerfile](Dockerfile) contains the same pinned dependencies with CPU-only PyTorch. Put the weights and data in a private folder outside Git, here `~/spine-3d`.

```sh
docker build -t spine-3d --build-arg UID=$(id -u) reconstruction
docker run --rm --init --network none --shm-size 2g \
  -v "$PWD":/app:ro -v ~/spine-3d:/data spine-3d \
  python reconstruction/segment.py --weights /data/weights --input /data/scan.nii.gz /data/prediction
```

Run the other scripts the same way. Under rootless Docker add `--user 0:0`, which maps to your own account on the host.

### Download the models for segmentation

If you already have compatible two-stage labels, skip to [Build the surfaces](#build-the-surfaces). Otherwise download **both ZIPs** from the [official TotalSpineSeg r20260730 release](https://github.com/neuropoly/totalspineseg/releases/tag/r20260730). Put them in `../weights` and keep their original names, or let `python reconstruction/get_weights.py ../weights` download and verify them.

- `Dataset101_TotalSpineSeg_step1_r20260730.zip`
- `Dataset102_TotalSpineSeg_step2_r20260730.zip`

Check the upstream terms before using the trained models. [segment.py](segment.py) verifies the published SHA-256 digests and extracts only the inference files. The repository contains no trained weights. Every inference run gets a new directory and its own copy of the checkpoints. Allow space for both archives, the extracted networks and the intermediate volumes.

## Prepare one series

Use one series of at least two aligned, regularly spaced classic MR DICOM slices. The [DICOM requirements](../README.md#mr-slices) apply.

```sh
python reconstruction/prepare.py ../private/series ../private/scan.nii.gz
```

The resulting NIfTI volume preserves the original pixel values and scanner geometry.

## Run both segmentation stages

Use the volume from the previous step or substitute your own 3D NIfTI scan with a valid affine and spatial units in millimetres.

```sh
python reconstruction/segment.py --weights ../weights --input ../private/scan.nii.gz ../private/prediction
```

The runner checks the input and both model downloads before creating the output directory. If a run fails after that directory exists, keep it for inspection and choose a new output path. The CPU runner uses one worker per stage. Convolution tiling reduces temporary memory use. Processing time and peak memory depend on the input volume.

Open `../private/prediction/step2_output.nii.gz` alongside the original scan in a volume viewer. Check orientation, coverage and labels before meshing. The label grid can have different dimensions from the source. Compare in physical coordinates. The first-pass estimates are also retained for inspection.

**For oblique acquisitions**, the default preserves the scanner affine. The optional `--model-axes` takes three reviewed orientation letters, one per voxel axis. Use this only if you have independently established the correct index frame. It changes the inference coordinate frame without interpolating the input. The inverse rigid transform returns predictions to scanner space. The code rejects shear and handedness changes. It cannot verify that a chosen orientation is anatomically correct.

## Build the surfaces

Start with `step2_output.nii.gz` or substitute your own two-stage label file. Use an unscaled, integer NIfTI volume in millimetres with at least one vertebral label. For other label schemes, see the [basic converter](../README.md#3d-surfaces).

```sh
python reconstruction/surfaces.py ../private/prediction/step2_output.nii.gz ../private/surfaces
python serve.py
```

Choose **Open file → Choose file** and open `../private/surfaces/model.spine-model.json`. The browser reads the file locally. Keep all files under `../private` out of Git.

Add `--smooth` to also write `model-smooth.spine-model.json`, a better looking copy with small detached specks reduced. Where the scan ends inside a structure, it closes the cut with a flat surface. That cap is not anatomy. `smooth.json` records how far each surface moved. Use it for display only and check anything unexpected against `model.spine-model.json`. It cannot be combined with `--exclude`.

Both files carry the predicted label numbers, so the viewer can name each vertebra and disc. The names are predictions. Counting errors shift every level.

This path expects background 0, cord 1, canal 2, vertebrae 11–50 and discs 63–100. When label 2 is present, the canal envelope includes the cord. Without label 2, the canal layer stays empty.

### Volume and mesh limits

Segmentation and surface extraction have different limits. Check the predicted label volume before meshing, since its grid can differ from the input scan.

| Stage | Limits |
| --- | --- |
| Segmentation input | 2–2048 voxels per axis, up to 134,217,728 voxels total |
| Label volume for either mesh converter | 2–1024 voxels per axis, up to 67,108,864 voxels total. The file and the decoded labels must each fit within 128 MiB. |
| Browser model | 600,000 vertices and 1,000,000 triangles in total, up to 24 MiB per encoded layer |

### Inspect the output

- Each part has an original `.ply` and a separate `-display.ply`. Their coordinates are in millimetres. `ras-from-mesh.txt` maps these meshes into scanner RAS. The browser export is centered and scaled for display.
- `checks.json` records connected components, open boundaries, winding, self-intersections and surface distances. The algorithm tries mild Gaussian smoothing and, away from cut ends, simplification. It preserves open acquisition boundaries and checks changes against each original surface. The 0.60 mm threshold, including a 0.04 mm search margin, limits display processing. It says nothing about segmentation accuracy.
- `contacts.json` lists contacts between parts before and after processing. Touching parts get an inset retry. The contact pass skips the cord only when the canal envelope already includes it. Remaining contacts and raw mesh defects need review.
- `bone-review.json` lists detached component candidates. **Nothing is removed automatically.** After inspecting the geometry, copy this file outside the run, put only reviewed `[triangle index, triangle count]` pairs from `candidates` into `islands` and rerun `surfaces.py` with a new output directory and `--exclude PATH_TO_COPY`. A changed mesh digest, unexpected size, repeated selection or attempt to remove a largest component stops the export. Exclusions affect only the final viewer JSON. Checks and PLY files describe the surfaces before exclusions.

## Verify without medical data

```sh
python -m unittest discover -s tests -p test_prepare.py
python reconstruction/test_pipeline.py
python reconstruction/bounded.py
python reconstruction/segment.py --weights ../weights --self-test ../private/network-check
```

The first three commands generate their own inputs. The last uses the two published networks on small synthetic tensors and checks tiled inference against standard inference. These checks cover implementation behavior. They do not validate clinical accuracy.

Segmentation can miss or mislabel structures, and processing can change the visible geometry. Do not use the output for diagnosis, treatment planning or clinical measurements.

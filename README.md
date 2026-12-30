<h1><img src="web/logo.svg" width="32" height="32" alt=""> Spine</h1>

Spine lets you compare MRI slices and explore a 3D spine model in your browser. Rotate the model, hide individual layers or adjust their opacity to see how the vertebrae, discs, spinal canal and cord fit together.

[**Demo video (MP4, 23 seconds)**](https://github.com/skilldeliver/spine/raw/refs/heads/main/docs/demo.mp4) · [Run locally](#run-locally) · [Open your own files](#open-your-own-files) · [Reconstruct a spine from MRI](reconstruction/README.md)

[![Spine showing a 3D model with separate controls for each anatomical layer](docs/preview.png)](https://github.com/skilldeliver/spine/raw/refs/heads/main/docs/demo.mp4)

The demo, screenshot and video are **entirely synthetic**. The browser generates the model and its cross sections from the same shapes. No patient data is included.

## Run locally

Use Python 3.10+ and a modern browser. The demo needs no extra Python packages. If you already downloaded the repository, open its folder and run only the last command.

```sh
git clone https://github.com/skilldeliver/spine.git
cd spine
python3 serve.py
```

On Windows, run `py -3 serve.py`. The viewer opens at [127.0.0.1:8791](http://127.0.0.1:8791/). If the port is busy, add `--port 9000`. Keep the terminal open while using Spine. Press Ctrl+C to stop the server.

- **Images** — Press Space to play or pause. Choose **Compare**, click a pane, then select a series. Use **Window** to adjust contrast.
- **3D model** — Drag to rotate, scroll to zoom and Shift-drag to pan. Try hiding the vertebrae or adjusting layer opacity. In models from the reconstruction pipeline, point at a part to see its name, click to keep the label, or choose **Show names** to list all vertebrae beside the model. Saved views last until you reload or open another file.
- **Help** — Select **?** for shortcuts. The toolbar also switches between English and German.

## Reconstruct from the browser

With Docker, Spine can do the whole job itself. Point it at a folder of MRI files, pick the scan folder in the browser, and it finds a suitable series, shows the images, builds the 3D model and opens it.

```sh
export SPINE_SCANS=/path/to/your/scans   # mounted read-only
export SPINE_USER="$(id -u):$(id -g)"    # under rootless Docker use 0:0
mkdir -p ~/spine-3d                      # private folder for models and results
docker compose build --build-arg UID="$(id -u)"
docker compose run --rm weights          # once, downloads about 2 GB
docker compose up -d viewer
```

Open [127.0.0.1:8791](http://127.0.0.1:8791/), choose **Open scan**, go to the folder and select **Use this folder**. Finished results stay in `~/spine-3d/results` and reopen without recomputing. Stop the service with `docker compose down`. To keep the settings, put the two `SPINE_` lines without `export` in a file named `.env` next to `compose.yaml`. Git ignores it. Write plain values there, such as `SPINE_USER=1000:1000`.

If the page says that the AI models are missing, run the `weights` command again. Images still open without them.

It reads uncompressed MR DICOM, including Enhanced multi-frame files and complete hospital CDs. A model needs a sagittal series. The service can take up to 11 GB of memory while it segments.

> The service listens on your computer only. The browser can browse folders below `SPINE_SCANS` and nothing else, and the source files are never changed. Results are not anonymized. Other programs and accounts on the same computer can reach the service while it runs. The container shares the host network so that the page can reach it.

## Open your own files

The viewer opens **Spine JSON files**. Choose **Open file → Choose file**. A study opens in **Images** and a model opens in **3D model**. Each file replaces the current session. Choose **Open file → Return to demo** to start over.

| What you have | What to do |
| --- | --- |
| A folder of MRI slices (DICOM) | [Convert the slices](#mr-slices) to `.spine-study.json` |
| A segmentation with anatomy already labeled (NIfTI) | [Build a model](#3d-surfaces) as `.spine-model.json` |
| An MRI scan you want to turn into a 3D model | Follow the [AI reconstruction guide](reconstruction/README.md) using Python 3.13 |

> **Keep medical files private.** The browser reads files in memory. The local server has no upload route. Conversion does not anonymize the data. Images can contain identifying text, and models can preserve personal anatomy. Keep inputs and exports outside Git and cloud-synced folders.
>
> Spine is for exploration only. Measurements are estimates and anatomy can be missing or mislabeled. Do not use it for diagnosis or treatment decisions.

### Set up the converters

For the first two workflows, use Python 3.12+ in a second terminal at the repository root. Create a private output folder outside the input series. The examples use `../private`. Existing files are never overwritten.

```sh
python3 -m venv ../spine-env
. ../spine-env/bin/activate
python -m pip install -r tools/requirements.txt
```

<details>
<summary>Windows PowerShell setup</summary>

```powershell
py -3 -m venv ../spine-env
..\spine-env\Scripts\Activate.ps1
python -m pip install -r tools/requirements.txt
```

</details>

### MR slices

```sh
python tools/convert_dicom.py ../private/series ../private/images.spine-study.json
```

Use classic, uncompressed, single-frame MR DICOM files from one study. The reader checks for a consistent, nonempty patient ID and omits it from the export. It skips `.DS_Store` and `Thumbs.db`. Move other unrelated files out of the folder.

Some scanners and hospital CDs store a whole series in one Enhanced (multi-frame) file. Split those first, then convert the new folder. The splitter ignores other files on the CD and leaves out names, IDs and dates. For 3D reconstruction, use one of the series folders it creates.

```sh
python tools/split_enhanced.py ../private/cd ../private/slices
python tools/convert_dicom.py ../private/slices ../private/images.spine-study.json
```

<details>
<summary>Supported DICOM formats and limits</summary>

- Unsigned little-endian MONOCHROME2 with 12 or 16 stored bits, linear windowing and identity rescaling.
- Aligned, regularly spaced slices. The reader orders them by physical position.
- Up to 512 images, 32 series, 2048 pixels per side, 16 MiB per file and 128 MiB total.

</details>

### 3D surfaces

```sh
python tools/convert_labels.py ../private/labels.nii.gz ../private/model.spine-model.json
```

Use an unscaled, integer 3D NIfTI segmentation with at least one vertebral label. Check the label numbers before converting.

| Mapping | Background | Vertebrae | Discs | Canal | Cord |
| --- | --- | --- | --- | --- | --- |
| Default | 0 | 1 | 2 | 3 | 4 |
| `--totalspineseg` | 0 | 11–50 | 63–100 | 2 | 1 |

The default mapping groups all bone together. Add `--totalspineseg` for compatible two-stage labels to preserve separate vertebrae. A missing canal label leaves the canal layer empty.

See [volume and mesh limits](reconstruction/README.md#volume-and-mesh-limits) for large files.

## Reconstruct a spine from MRI

The [reconstruction guide](reconstruction/README.md) explains how to turn one MRI series into a model on your CPU. It covers setup, how to download the [model weights](https://github.com/neuropoly/totalspineseg/releases/tag/r20260730) and how to check the resulting surfaces.

1. [Prepare](reconstruction/prepare.py) a 3D volume from DICOM slices, preserving scanner geometry.
2. [Segment](reconstruction/segment.py) the anatomy with two passes of [TotalSpineSeg](https://github.com/neuropoly/totalspineseg), built on [nnU-Net v2](https://github.com/MIC-DKFZ/nnUNet) and [PyTorch](https://github.com/pytorch/pytorch).
3. [Build surfaces](reconstruction/surfaces.py) with Marching Cubes and export a separate display copy for the viewer.

## How it works

| Component | Implementation |
| --- | --- |
| [Demo model](web/demo-model.js) and [slices](web/demo.js) | Procedural geometry, triangle intersections and grayscale shading |
| [Image viewer](web/pane.js) | Canvas 2D with 16-bit pixel input, windowing and playback |
| [3D viewer](web/model.js) | [WebGL 2](web/model-gpu.js) with a software rendering fallback |
| [Local server](serve.py) and [importer](web/import.js) | Loopback only, fixed UI assets and two validated JSON formats |
| [DICOM](tools/convert_dicom.py) and [NIfTI](tools/convert_labels.py) tools | pydicom, NiBabel, NumPy and scikit-image |

## Tests

With the [conversion environment](#set-up-the-converters) active, run `python -m unittest discover -s tests -v`. The tests generate temporary inputs. The [reconstruction tests](reconstruction/README.md#verify-without-medical-data) use a separate environment.

<details>
<summary>Browser tests with Playwright and Chromium</summary>

Use Node.js 20+ and npm. Start `python3 serve.py --no-browser` on the default port. In another terminal at the repository root, install the test dependencies once.

```sh
npm --prefix tests ci
npm --prefix tests run install-browser
```

Run `npm --prefix tests test` to check playback, measurements in Compare, 3D controls, local imports and browser requests. To test software rendering, run `SPINE_CPU=1 npm --prefix tests test`. In PowerShell, set `$env:SPINE_CPU='1'` before running the test.

</details>

## Contributing

[.gitignore](.gitignore) ignores new files by default to keep study data out of Git. Add each new source file by its exact path. Review `git status --short` and `git diff --cached` before committing. Use generated inputs for tests and screenshots.

The bundled DM Sans font uses the [SIL Open Font License](web/fonts/dmsans-OFL.txt).

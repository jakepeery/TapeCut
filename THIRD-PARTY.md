# Third-party software

TapeCut's own code is under the [PolyForm Noncommercial License](LICENSE.md). The
installer and the source setup also include the programs and libraries below,
each under its own licence. Their licence files are installed with them (in the
installed app's `_internal` folder, or in `lib/` when running from source).

## Always included

| Component | Licence | Used for |
|---|---|---|
| FFmpeg 9.0 (essentials build by gyan.dev, through imageio-ffmpeg) | GPL 3.0 | Reading and writing video. TapeCut runs it as a separate program. Source: <https://ffmpeg.org/download.html> and <https://www.gyan.dev/ffmpeg/builds/> |
| imageio-ffmpeg | BSD 2-Clause | Finding the FFmpeg program |
| PyAV | BSD 3-Clause | Playback and writing clips |
| NumPy | BSD 3-Clause and others | Number crunching |
| Pillow | MIT-CMU | Pictures |
| Python 3.12 (installer only) | PSF | Running TapeCut |

## AI features (included as packages; models are downloaded separately)

| Component | Licence |
|---|---|
| ONNX Runtime with DirectML | MIT |
| OpenCV (headless) | Apache 2.0 |
| RapidOCR, with its PaddleOCR text models | Apache 2.0 |
| Hugging Face tokenizers | Apache 2.0 |
| Shapely, protobuf, SymPy, mpmath | BSD |
| pyclipper, PyYAML, six | MIT |
| flatbuffers | Apache 2.0 |
| packaging | Apache 2.0 or BSD 2-Clause |

## Models downloaded by Help > Download AI models

These are not shipped with TapeCut. Each user downloads them from the publisher
and accepts that publisher's licence.

| Model | Licence | From |
|---|---|---|
| YuNet face detector | MIT | OpenCV model zoo |
| SFace face recogniser | Apache 2.0 | OpenCV model zoo |
| MobileCLIP-S0 | Apple Machine Learning Research Model licence (research use) | <https://huggingface.co/apple/MobileCLIP-S0>, ONNX copy by Xenova |

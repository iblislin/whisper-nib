# Third-party software in the whisper-server CUDA image

The image is the upstream speaches CUDA image with a small wrapper on top (an entrypoint that
reads the backend key from a file, a non-root user, a `/licenses` folder). Everything below
comes from the upstream image; this folder carries the notices it requires.

| Component | Licence | Where its text is in this image |
|---|---|---|
| [speaches](https://github.com/speaches-ai/speaches) v0.8.3 (commit `c78b77d5ce56f8c1042f6bc11209697cca2b2445`) | MIT | `/licenses/speaches-LICENSE.txt` |
| NVIDIA CUDA runtime libraries, cuBLAS, cuDNN, NCCL, NPP and the other `cuda-*` / `libcu*` / `libnccl2` / `libnpp-*` Debian packages of the base | NVIDIA CUDA Toolkit / SDK End User License Agreement (proprietary, redistributable in this form; the image is for use on NVIDIA GPUs) | `/licenses/debian/<package>/copyright` |
| ffmpeg and its libraries (`libav*`, `libsw*`, ...) installed by the upstream image, and the other Debian packages of the Ubuntu 24.04 base | Mostly LGPL-2.1+ and GPL-2+ (ffmpeg as built by Ubuntu); each package's own terms | `/licenses/debian/<package>/copyright` |
| Python packages in the speaches virtual environment (faster-whisper, CTranslate2, FastAPI, ...) | each package's own licence, mostly MIT, BSD and Apache-2.0 | `/licenses/python-packages/<package>/` |
| The wrapper added by WhisperNib (`entrypoint.sh`) | Apache-2.0 | `/licenses/LICENSE`, `/licenses/NOTICE` |

`/licenses/python-packages.txt` lists the installed Python packages with their versions.

The model weights are not part of the image: they are downloaded or mounted when the container
runs, and each model has its own licence (see `docs/models.md`).

The NVIDIA components are covered by NVIDIA's licence agreement, not by the Apache-2.0 licence of
WhisperNib. If you redistribute this image, the same terms apply to you.

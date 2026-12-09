# Third-party software in the whisper-server Vulkan image

NOT YET RELEASED: see the header of the Dockerfile. The image is the upstream LocalAI Vulkan image
with its whisper.cpp backend installed and a `/licenses` folder added.

| Component | Licence | Where its text is in this image |
|---|---|---|
| [LocalAI](https://github.com/mudler/LocalAI) v5.2.0 (commit `238b1cbdb5d3c60cb33e62f3afef347c520a6921`) | MIT | `/licenses/LocalAI-LICENSE.txt` |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (commit `19788774`, as built into LocalAI's whisper backend image) | MIT | `/licenses/whisper.cpp-LICENSE.txt` |
| Mesa, the Vulkan loader and the other Debian packages of the Ubuntu 24.04 base | each package's own terms | `/licenses/debian/<package>/copyright` |
| The wrapper added by WhisperNib (the Dockerfile) | Apache-2.0 | `/licenses/LICENSE`, `/licenses/NOTICE` |

LocalAI's Go dependencies are compiled into its binary; their notices are in LocalAI's own
repository at the commit above. The model weights are not part of the image: each model has its
own licence (see `docs/models.md`).

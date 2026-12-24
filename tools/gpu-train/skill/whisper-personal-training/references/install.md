# Install the new model as a choice, and switch back (SKILL.md step 7)

The new model is installed next to the current one, **not switched on**. The user switches when
they want to, and can switch back at any time. Do not edit the app's configuration yourself: tell
the user what to click.

## Which file for which app

| WhisperNib | Engine | File |
|---|---|---|
| Windows installer, Linux AppImage, with a graphics card | whisper.cpp | `ggml-<run>-q8_0.bin` (one file, about 0.9 GB) |
| Windows installer, Linux AppImage, without a graphics card | whisper.cpp | `ggml-<run>-q6_k.bin` (one file, about 0.7 GB): faster on the processor, accuracy as good as far as the project could measure |
| Linux source checkout with faster-whisper (goes away in 0.5.0) | CTranslate2 | the folder `<run>-ct2/` (holds `model.bin`) |

A `ggml-<run>-f16.bin` (about 1.6 GB, more precise) works like the other ggml files.

## Where to put it

A folder of its own, for example `Documents/WhisperNib personal models/<run>/` (Windows) or
`~/.local/share/whispernib-personal/<run>/` (Linux).

**Not** in the app's `models` folder: the app uses the newest `ggml-*.bin` in it by itself
(Windows `%LOCALAPPDATA%\WhisperNib\models\`, AppImage `~/.config/WhisperNib-AppImage/models/`; docs/models.md, "Resolution order"), so a file put
there is switched on at the next start.

From a remote host, copy the files back with `rsync -a` or `scp` over ssh.

## Switching to it, and back

1. Before switching, have the user note the current value of **Settings > Model > Model path**
   (「設定 › 模型 › 模型路徑」). Empty means the default model.
2. To switch: in the same field, **Browse** (「瀏覽」) to the ggml file or the `-ct2` folder, then
   **Apply** (「套用」). The engine reloads; the Status page shows the model in use.
3. To switch back: browse to the noted path again, or **Clear** (「清除」) when it was empty, then
   Apply.

Linux source checkout, as a profile instead (the app reads it, `bin/whisper-profile` selects it):
write `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles/<run>.yaml`

```yaml
# <run>: personal LoRA model trained with the whisper-personal-training skill
model_options:
  local:
    model_path: /absolute/path/to/<run>-ct2
```

then `whisper-profile <run>` switches to it and `whisper-profile none` back. Creating the file does
not switch anything.

## After installing

Suggest a few days of normal dictation before deciding. The comparison of step 6 is the evidence;
the user's experience decides. Deleting the model is deleting its folder (after switching back).

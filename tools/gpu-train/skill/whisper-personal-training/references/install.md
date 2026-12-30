# Install the new model as a choice, and switch back (SKILL.md step 7)

The new model is installed next to the current one, **not switched on**. The user switches when
they want to, and can switch back at any time. Do not edit the app's configuration yourself: tell
the user what to click.

## Which file for which app

| The user's computer | File |
|---|---|
| with a graphics card | `ggml-<run>-q8_0.bin` (one file, about 0.9 GB) |
| without a graphics card | `ggml-<run>-q6_k.bin` (one file, about 0.7 GB): faster on the processor, accuracy as good as far as the project could measure |

A `ggml-<run>-f16.bin` (about 1.6 GB, more precise) works like the others. The folder `<run>-ct2/` is
only for the comparison of step 6: WhisperNib cannot run it.

## Where to put it

A folder of its own, for example `Documents/WhisperNib personal models/<run>/` (Windows) or
`~/.local/share/whispernib-personal/<run>/` (Linux).

**Not** in the app's `models` folder (Windows `%LOCALAPPDATA%\WhisperNib\models\`, AppImage
`~/.config/WhisperNib-AppImage/models/`): with an empty Model path the app chooses a file there by itself
(docs/models.md, "Resolution order"). Version 0.5.0 and older take the newest one, so a file put there is
switched on at the next start.

From a remote host, copy the files back with `rsync -a` or `scp` over ssh.

## Switching to it, and back

1. Before switching, have the user note the current value of **Settings > Model > Model path**
   (「設定 › 模型 › 模型路徑」). Empty means the default model.
2. To switch: in the same field, **Browse** (「瀏覽」) to the ggml file, then
   **Apply** (「套用」). The engine reloads; the Status page shows the model in use.
3. To switch back: browse to the noted path again, or **Automatic** (「自動」) when it was empty, then
   Apply.

Linux source checkout, as a profile instead (the app reads it, `bin/whisper-profile` selects it):
write `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles/<run>.yaml`

```yaml
# <run>: personal LoRA model trained with the whisper-personal-training skill
schema_version: 10
model_options:
  whispercpp:
    model_path: /absolute/path/to/ggml-<run>-q8_0.bin
```

then `whisper-profile <run>` switches to it and `whisper-profile none` back. Creating the file does
not switch anything.

## After installing

Suggest a few days of normal dictation before deciding. The comparison of step 6 is the evidence;
the user's experience decides. Deleting the model is deleting its folder (after switching back).

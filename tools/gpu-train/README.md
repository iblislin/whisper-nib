# tools/gpu-train

Scripts that were run on a remote multi-GPU machine to train the r3.2 model (see
`docs/models/breeze-turbo-r32.md`) and its round-4 successor. They need GPU libraries (torch,
transformers, peft, ...) and are not exercised by the test suite; `python -m py_compile` is the
only check done in this repository.

| File | Role |
|---|---|
| `build_train_mix_r31.py` | builds the training mix (round 3.2 used it unchanged); imports the two label helpers below |
| `build_train_mix_r4.py` | round-4 copy of the above plus an opt-in extra manifest |
| `train_lora_r32.py` | LoRA training (single GPU or `torchrun` DDP) |
| `merge_and_convert.sh` | merges the LoRA into the base model and converts it to CTranslate2 |
| `pipeline_r4.sh`, `launch_r4.sh` | the round-4 pipeline and its container launcher; the training directory on the GPU machine is `$GPU_TRAIN_DIR`, else `~/gpu-train` |
| `clean_labels.py` | removes whitespace between two CJK characters in a label; `--selftest`, `--check-jsonl` |
| `label_norm_r31.py` | label normalisation (`！` to `。`, U+FFFD removal, collapsing runs of marks) plus its gate; `--selftest`, `--check-jsonl` |
| `deadline_util.py` | `parse_deadline()`: ISO-8601 deadline that must carry a UTC offset (a naive string is refused) |

The helpers are imported by file location (`sys.path` is set to the script's own directory), so
keep them next to the scripts that use them.

## Vocabulary files (not in the repository)

`train_lora_r32.py` builds the `<|startofprev|>` prompts from two plain-text files that hold the
maintainer's personal vocabulary. They are deliberately not committed. Supply your own:

| Option / environment variable | Format |
|---|---|
| `--hotwords-file` / `WW_HOTWORDS_FILE` | UTF-8, the hotwords string exactly as you pass it to the program's `hotwords` setting: terms separated by commas, normally one line (newlines are read as spaces; surrounding whitespace is stripped). 25 % of the prompted rows use this string verbatim, in file order. |
| `--terms-file` / `WW_TERMS_FILE` | UTF-8, one term per line. Blank lines and lines starting with `#` are ignored. Together with the terms from the hotwords file this is the vocabulary that the other prompted rows sample 5 to 60 terms from. Duplicates are dropped. |

Example (any terms will do; these are placeholders):

```
# hotwords file: one comma-separated line
Docker, Kubernetes, GitLab, Kafka

# terms file: one per line
# infrastructure
Harbor
Prometheus
```

If neither the option nor the environment variable is given, or the file does not exist,
`train_lora_r32.py` stops at startup with an error that names the missing option.
`pipeline_r4.sh` passes `/work/train/r32_live_hotwords.txt` and `/work/train/r32_terms.txt`, that is,
the container mount of the training directory; place your two files there under those names when
using the pipeline.

## Checks

```
python3 clean_labels.py --selftest
python3 label_norm_r31.py --selftest
python3 deadline_util.py
python3 -m py_compile build_train_mix_r31.py train_lora_r32.py clean_labels.py label_norm_r31.py deadline_util.py
```

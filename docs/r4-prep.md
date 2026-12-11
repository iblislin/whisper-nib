# Round 4 準備狀態（2026-11-27）

> **r4 已在 2026-12-11 訓練完成。** 結果、評估與當天的決定見 [`r4-results.md`](r4-results.md)；
> 下面是訓練前的準備紀錄，保留原樣。

**TL;DR：** r4 的程式與指令都已就緒，遠端 GPU 機器上的 20 步 trial 已用公開資料跑通（以 iblis 身分寫出 checkpoint）。
正式訓練還卡在兩件事：**（1）eval set 還沒錄**（沒有它，建置工具會拒絕產生可訓練的使用者資料集）；
**（2）需要你決定能不能把標註文字送到遠端 GPU 機器**（目前只有 wav 檔有常設授權，文字沒有）。

r4 = r3.2 的配方（同一份公開 mix、同樣的種子、標籤正規化與閘門、prompt conditioning、1,793 步、同樣的
LoRA 超參數）＋你自己標註過的錄音。公開資料照舊全部放進來，避免遺忘（catastrophic forgetting）。

## 已就緒

| 項目 | 位置 | 狀態 |
|---|---|---|
| 使用者資料集建置工具 | `tools/build_r4_user_set.py` | 完成，17 個單元測試通過 |
| 單元測試 | `tests/test_build_r4_user_set.py` | 全用暫存目錄的合成資料，不碰 `recordings/` |
| 遠端 GPU 機器 mix 建置 | `gpu-host:~/gpu-train/train/build_train_mix_r4.py`（副本在 `tools/gpu-train/`） | 完成；不給 `--user-manifest` 時等同 r3.2 的 mix |
| 遠端 GPU 機器 pipeline | `gpu-host:~/gpu-train/train/pipeline_r4.sh`（副本在 `tools/gpu-train/`） | 完成；trial 已實跑 |
| 遠端 GPU 機器 啟動腳本 | `gpu-host:~/gpu-train/train/launch_r4.sh`（副本在 `tools/gpu-train/`） | 完成；已實跑 trial |

`tools/build_r4_user_set.py` 做的事：

- 讀 `recordings/corrections.jsonl`，每個 wav 取**最後一筆**有 action 的紀錄（與 `src/whisperwriter/ui/correction_popup.py` 同一規則），
  只留 `accept` / `edit`；參考答案用 `corrected`，**從不使用 `draft`**。
- 標籤正規化從遠端 GPU 機器的 `clean_labels.py` 與 `label_norm_r31.py` 逐字移植（順序同 `build_train_mix_r31.py`：先清 CJK 間空白，
  再 `normalise_label`），並以兩支原檔自己的 self-test 案例驗證一致。另外先去掉頭尾空白。
- 排除：eval set 裡的錄音、`recordings/labeled/` 裡找不到的 wav、檔頭讀不到的 wav、超過 30 秒的錄音
  （Whisper 一次只看 30 秒，超過的話音訊會被截斷、標籤卻是全文）、正規化後為空的標籤。
- 連續錄音（rc.5 項目 26）的片段會帶三個額外欄位：`session`（整段連續錄音的開始時間）、`segment`（第幾段，從 1 算起）、
  `context`（送給模型的前一段文字，原樣；沒有就是空字串）。來源是 `recordings/sessions.tsv`，不在裡面的錄音（單次口述、
  舊錄音）仍然只有 `audio` / `duration` / `text` 三個欄位；沒有這個檔案或檔案壞了也照常建置。遠端 GPU 機器的 mix 建置只讀那三個欄位，不受影響。
- **標註規則（連續錄音）**：標註永遠是一個 wav 一筆。每一段的文字只對應它自己的音訊，不要把前一段或後一段的字補進來；
  一個字被切在兩段的交界時，在兩段各自修正（各自只寫自己聽得到的那一半）。`context` 只是當時給模型的提示，不是標註的一部分，
  也不要因為它而改標註。
- 呼叫 `store.eval_wavs(rec_dir, strict=True)`，並在寫檔前**斷言**訓練集與 eval set 不相交（用明確的 `raise`，`python -O` 拿不掉）。
- **eval set 在別台機器錄的時候**（2026-12-11：r4 的 eval set 是在 Windows 那台錄的，這台的 `recordings/` 沒有 `evalset/`）：
  用 `--evalset-dir DIR`（可重複）指定那份 eval set，`DIR` 是含 `evalset/evalset.jsonl` 的資料夾或 `evalset/` 本身。
  它一律嚴格讀取（不存在、是空的、或資料夾裡沒有任何 `.wav` 都會失敗，`--dry-run` 也一樣），本機的 eval set 有的話再寬鬆地併進來。
  兩台機器各自命名檔案，只比檔名證明不了不相交，所以工具另外對**每個 eval wav 與每個留下的訓練 wav 算 sha256**，
  有任何一個訓練 wav 的音訊位元組與 eval wav 相同就拒絕寫出 manifest（exit 3）。輸出的 `eval_audio_hashed`、
  `train_audio_hashed` 是這項檢查實際涵蓋的檔案數。
- 輸出到 `~/.local/share/whisper-r4/user_set.jsonl`（目錄 700、檔案 600），不會進 repo；只印數量與分鐘數。
- 沒有 `--dry-run` 時，eval set 不存在或是空的就直接失敗（exit 2）。加了 `--dry-run` 才會容忍，同時印出醒目警告，
  並把 manifest 寫到 `~/.local/share/whisper-r4/dry/`。`launch_r4.sh`、`pipeline_r4.sh` 和
  `build_train_mix_r4.py` 這三層都會拒絕 `dry/` 底下的路徑（包括經由 symlink 指進去的情況，已實測）。

遠端 GPU 機器端的差異（相對於 r3.2）：

- **container 以你的 uid/gid 執行**（`--user "$(id -u):$(id -g)"`、`HOME=/tmp/home`），產出不再是 root 所有。
  共用的 HF cache 是先前幾輪以 root 寫入的，所以改成**唯讀**掛載並設 `HF_HUB_OFFLINE=1`（base model 已在 cache 裡，實測可載入）。
- GPU 要明確指定：`--gpu 1`（只用 GPU 1，單一 process，`--grad-accum 2` 維持 r3.2 的有效 batch 32）或 `--gpu all`（兩張，DDP）。
  啟動前會重新讀 `nvidia-smi`，選到的 GPU 用量超過 100 MiB 就拒絕啟動。
- 使用者資料用 `--user-dir DIR` 傳入，唯讀掛載在 `/work/user`；目錄必須是 mode 700。正式執行沒有使用者資料會被拒絕。
- 輸出：`train/r4data/real`、`models/r4`、`eval/results/r4`、`logs/train/r4`（marker 為 `R4_DONE` / `R4_FAILED`）。
- 評估：r4 在兩個公開集（formosaspeech、CV zh-TW test）、兩種 decode 模式、有／無 hotwords；報告與 r3.2 既有的結果（唯讀）並排。
- 訓練 deadline 改成啟動後 `--deadline-hours` 小時（預設 10），不再寫死日期。

## Trial 結果（公開資料，無任何使用者資料）

2026-11-27 在 GPU 1 上跑（啟動前兩張卡都是 0 MiB）：mix 截到 400 列，20 個 optimizer step，每 10 步存一次 checkpoint。
從建置 mix、通過所有閘門到寫出 `step-10`、`step-20` 與 `final` 都成功；peak VRAM 7.12 GB；
單卡一步約 9 秒，換算正式的 1,793 步約 **4.5 小時**（`--gpu 1`）。輸出檔案擁有者都是 `iblis`。trial 的 checkpoint 之後已刪除。

## 使用者資料集規模（只有數量）

以 `--dry-run` 量測（2026-11-27，eval set 尚未錄，所以這次**沒有**排除任何 eval 錄音）：

| 項目 | 數量 |
|---|---|
| `corrections.jsonl` 行數 | 313 |
| 有 action 的不同 wav | 289 |
| 　其中 accept／edit／其他（例如 exclude） | 166／119／4 |
| `labeled/` 裡找不到 wav | 17 |
| 超過 30 秒 | 10 |
| **可用於訓練** | **258 段，共 33.59 分鐘** |

eval set 的抽樣器本來就會避開已標註過的錄音，所以錄完 eval set 後這個數字預期不會變；正式建置時會再量一次。
**258 段在 r3.2 約 15,900 列的 mix 裡只佔約 1.6 %**，預設只放一份（`--user-copies 1`）。要不要重複放幾份是開放的決定，見下方。

**Windows 那台機器上的標註還沒有併進來**，上面的數字只有這台工作站的 `recordings/`。

## 需要你決定的事

1. **標註文字能不能送到遠端 GPU 機器？**（必要）常設授權只涵蓋把 **wav 檔**複製到遠端 GPU 機器（目錄 700、檔案 600、用完 shred），
   不包含逐字稿／標籤。沒有文字，遠端 GPU 機器就無法用你的資料訓練。
   - 替代方案「在本機訓練」不可行：本機 GPU 只有 8 GB，而且 live 的 `whisperwriter.service` 正佔用它；
     r4 trial 在遠端 GPU 上光是單卡就用到 7.12 GB 的 peak VRAM。
   - 若同意：文字只會存在 `~/gpu-train/private-r4/`（700／600）以及 pipeline 產生的 mix 檔
     `train/r4data/real/train_mix.jsonl` 與 `train/r4data/checks/train_mix.jsonl`；pipeline 的 log 只有數量（閘門用 `--check-all`，不用 `--show`）。
     訓練完要把這些全部 shred（指令在下方）。
2. **GPU 0 能不能用？** `--gpu all`（DDP）約 2.5 小時；只用 GPU 1 約 4.5 小時。預設寫的是 `--gpu 1`。
3. **使用者資料要放幾份？** 預設 1 份（約 1.6 %）。`build_train_mix_r4.py --user-copies N` 可以調，但 pipeline 目前沒有把它開出來；要改的話是一行。

## 正式執行的指令

前提：eval set 已錄好，且你已同意把標籤文字送到遠端 GPU 機器。

```bash
# 1. 本機：建立可訓練的使用者資料集（沒有 --dry-run；eval set 不存在就會失敗）
cd ~/git/whisper-writer
PYTHONDONTWRITEBYTECODE=1 ~/venv/whisper-writer/bin/python tools/build_r4_user_set.py

# 2. 複製到遠端 GPU 機器（需要你的同意：這一步會送出標籤文字）
ssh gpu-host 'install -d -m 700 ~/gpu-train/private-r4 ~/gpu-train/private-r4/wav'
scp ~/.local/share/whisper-r4/user_set.jsonl gpu-host:gpu-train/private-r4/user_set.jsonl
jq -r .audio ~/.local/share/whisper-r4/user_set.jsonl \
  | rsync -a --files-from=- recordings/labeled/ gpu-host:gpu-train/private-r4/wav/
ssh gpu-host 'chmod 600 ~/gpu-train/private-r4/user_set.jsonl ~/gpu-train/private-r4/wav/*'

# 3. 遠端 GPU 機器：CPU 閘門先跑一次（完整建置與所有閘門，不訓練）
ssh gpu-host 'cd ~/gpu-train/train && ./launch_r4.sh bt-r4-checks --gpu 1 --checks-only --user-dir ~/gpu-train/private-r4'
ssh gpu-host 'cat ~/gpu-train/logs/train/r4/checks/r4-pipeline.log; ls ~/gpu-train/logs/train/r4/checks/CHECKS_OK'

# 4. 遠端 GPU 機器：正式訓練（GPU 1；GPU 0 有同意才改成 --gpu all）
ssh gpu-host 'cd ~/gpu-train/train && ./launch_r4.sh bt-r4 --gpu 1 --user-dir ~/gpu-train/private-r4'
ssh gpu-host 'tail -3 ~/gpu-train/logs/train/r4/r4-final.log; ls ~/gpu-train/logs/train/r4/'   # 進度 / R4_DONE
ssh gpu-host 'cat ~/gpu-train/eval/results/r4/REPORT.md'                                          # 完成後

# 5. 訓練完：清掉遠端 GPU 機器上所有含使用者文字或聲音的檔案
ssh gpu-host 'find ~/gpu-train/private-r4 ~/gpu-train/train/r4data/real ~/gpu-train/train/r4data/checks \
  -type f -exec shred -u {} + && find ~/gpu-train/private-r4 ~/gpu-train/train/r4data/real \
  ~/gpu-train/train/r4data/checks -depth -type d -empty -delete'
```

模型在 `gpu-host:~/gpu-train/models/r4/r4-final-ct2`（CT2 fp16，faster-whisper 可直接載入）。
個人聲音上的比較請用本機的 eval set 評分工具（`src/whisperwriter/evalset/score.py`），不要用舊的 22 段標註集，那份偏向 r3。

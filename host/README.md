# Buddy Host

AI Buddy Tour v2 的家中主機服務。需要 [uv](https://docs.astral.sh/uv/)，Python 固定 3.12。

```bash
uv sync                      # 一般開發（FastAPI、測試）
uv sync --group speech       # 要實際合成語音時（torch、Whisper、備用的 KittenTTS 2，約數 GB）
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run python -m buddy_host  # 啟動服務（旅程與問答端點會回 503，沒有指定準備器）
uv run python -m buddy_host --replay-dir DIR     # 重播既有介紹，不呼叫 Claude；問答回固定的假答案（提示音）
uv run python -m buddy_host --max-llm-calls N    # 真實準備與問答；兩者共用每一趟的 Claude 呼叫硬上限 N 次
uv run python -m buddy_host --live                # 同上，上限在 App 的設定頁調整；常駐服務用這個
```

主機上的設定與機密一律放在 `~/.buddy-host/`（可用 `BUDDY_HOST_HOME` 改位置），**不入 repo**：

| 檔案／目錄 | 內容 |
|---|---|
| `config.toml` | `listen_host`（Tailscale 位址，不接受 `0.0.0.0`）、`listen_port`、`token`、`voice`（用哪個參考聲音，預設 `F2`）、`speech_engine`（`omnivoice` 預設，或 `kitten`，見「合成引擎」） |
| `claude-token` | `claude setup-token` 產生的 OAuth token（只用 Claude Pro 訂閱，不用 API key） |
| `voice/<名稱>/` | 參考聲音 `ref_24k.wav` 與逐字稿 `ref_text.txt`（缺逐字稿會直接報錯）；選填的 `voice.toml` 是這個聲音的語速、停頓、App 上的名稱與描述（見下方「聲音設定」），**有 `voice.toml` 的才列在 App 上**；選填的 `ref_omnivoice.wav`＋`ref_omnivoice.txt` 是 OmniVoice 專用的參考錄音 |
| `usage.jsonl` | 每次 Claude 呼叫的用量紀錄 |
| `journey.json` | 旅程記憶：這趟去過哪裡、用了幾次 Claude，以及永久記錄講過的景點與稿子（是位置歷史，不入 repo；壞檔會改名留存） |
| `shelf/` | 準備好、還沒聽過的介紹：`stories.json` 與各段錄音的副本（權限 0700；是位置歷史，不入 repo）；聽完、按不聽了或滿 30 天就刪 |
| `out/`、`cache/` | 合成產物、驗收紀錄、Overpass／Wikipedia 快取 |
| `out/reports/` | 每趟一份用量報告 `tour-<開始時間>.json`（見下方「額度與用量報告」） |
| `logs/host.log` | 主機日誌（見下方「日誌」） |
| `logs/voicestudio.log` | VoiceStudio 後端自己的輸出（超過 10 MB 時，下次啟動換新檔、留一份舊的） |

## 日誌（`buddy_host.logs`）

`~/.buddy-host/logs/host.log`；在終端機手動執行時也印到畫面上。每一行（含 traceback 與 uvicorn 的存取紀錄）都是
`時間＋時區 等級 來源：內容`：

```
2026-12-25 15:04:05+0800 INFO buddy_host.tour.session：出發：新的一趟
2026-12-25 15:04:05+0800 INFO buddy_host.tour.session：開始準備介紹：25.0560,121.5100
2026-12-25 15:07:12+0800 INFO buddy_host.tour.session：發布介紹 #1：霞海城隍廟（34.7 秒）
2026-12-25 15:07:12+0800 INFO buddy_host.tour.session：準備完成：花了 187 秒，做好 1 段
```

- 旅程事件：出發／接續、準備的開始與結果（花了幾秒、做好幾段、失敗原因）、發布、播完、停止原因、額度恢復、換聲音、結束；
  問答只記編號與結果，不記問題與回答的內容（內容在 `qa-history.jsonl`，見「問答 API」）。只看旅程、不看存取紀錄：`grep -v uvicorn.access host.log`。
- 每個檔案 10 MB、留 5 份舊的（`host.log.1`～`.5`），合計最多 60 MB。launchd 接住的 `host.out.log`／`host.err.log` 不會自己輪替，
  所以常駐時日誌不往那裡寫；裡面只剩日誌設定好之前就失敗的錯誤（例如套件沒裝）。
- App 的 token、`sk-ant-…` 與 IP／`*.ts.net` 位址（127.x 除外）寫出去之前就遮掉。**裡面仍有去過的地方與座標**，貼到公開的 issue 之前先看過。

## 語音管線（`buddy_host.speech`）

稿子 → 前處理（數字轉中文、去假名、切句、併成約 60 字一段）→ 合成（OmniVoice）→
Whisper 轉寫比對 CER（阿拉伯／中文數字先統一）→ 不合格換 seed（最多 4 次）→ 拆句 →
拆分句 → 大致唸對的收下最好的一版，錯太多才跳過
（句首唸錯的版本會先退回重做，到最後都沒有更好的才收下）。每段每次嘗試的 seed 與 CER 都寫進 `*.log.json`，
跳過的句子在主機日誌留一筆 `合成一直不過，丟掉這一句`，收下但不準的留 `唸得不準但收下`
（會寫出那句原文與聽到的字，貼到公開的地方之前先看過；問答只記有這回事，不寫原文）。
回答問題時有人在等：CER 0.20 以內第一次就收，最多做 3 次，不拆句（`answer_cer`、`answer_tries`）。

成品最後調到 −16 LUFS 附近（`speech/loudness.py`：整段放大，尖峰限制在 −1 dBFS；實際約 −16 到 −18），驗收聽的是
原本的聲音。

- **比讀音、不比字形**（`speech/cer.py`，用 pypinyin）：Whisper 愛寫同音的常用字（殿→店），聽寫的字讀得出原稿的音就不算錯；聲調不同仍算錯
  （聽寫的是多音字時，任何一個讀音對得上就算對）。
- **引擎唸不出的地名用字**（艋舺、赤崁、猴硐…）在合成前換成同音字，表在 `speech/text_prep.py` 的 `_RESPELLED_*`；稿子與 App 顯示的不變。
  聽到新的唸錯就加進去。

```bash
uv run python -m buddy_host.speech --text-file 稿子.txt --name demo
uv run python -m buddy_host.speech --text-file 稿子.txt --name demo --voice M1 --answer  # 當成回答問題
```

### 合成引擎（`speech/voicestudio.py`、`config.toml` 的 `speech_engine`）

- **`omnivoice`（預設）**：透過這台 Mac 上的 [VoiceStudio](https://github.com/debpalash/VoiceStudio)（0.5.7）。真實模式與命令列工具會
  自己啟動它的後端（只綁 `127.0.0.1:3911`，不必開桌面 App），已經有一個在跑就共用；主機結束時一起關掉。
  全程在本機：後端帶著 `HF_HUB_OFFLINE=1`，不連雲端、不付費。權重是 CC-BY-NC，**限個人使用**。
- 送進引擎前，文字與逐字稿會轉成**簡體**：OmniVoice 讀繁體會唸歪（「誰」「等連上了」）。稿子、畫面與驗收仍是繁體。
- **當掉、卡住或一直回 5xx**：重啟後端再試一次（單次上限 45 秒，剛啟動時 90 秒）；還是不行才算這一段失敗，介紹走既有的退避重試，
  問答跳過那一段。主機本身不會掛掉。M6 實測：合成途中砍掉後端 17 秒恢復，模型卡住 70 秒恢復。
- **`kitten`**：KittenTTS 2，只當退路，不會自動切換。兩個引擎的音檔分開放（聲音鍵不同），切過去之前要先用它產生固定短句。
- 設計與實測：`docs/superpowers/specs/2026-12-25-voicestudio-tts-design.md`。

### 聲音設定（`voice/<名稱>/voice.toml`，選填）

每個聲音可以自己調。語速用 1.0（2026-12-30 使用者比較 1.0、1.1、1.2 後選的；OmniVoice 的 M1 約 4.6 字／秒）：

```toml
speed = 1.0                      # 語速倍率（0.5～2.0），主動介紹與回答問題都套用
answer_max_pause_seconds = 0.45  # 只有回答問題時，超過這個長度的停頓縮到這個長度
display_name = "示範女聲"              # App 上顯示的名稱（預設為資料夾名）
description = "女聲・溫暖"          # App 上的簡短描述
character = "curls"              # App 主畫面的人物：shades（墨鏡）、curls（捲髮眼鏡）、chic（長髮西裝）、sweet（瀏海及肩髮）；沒寫用 shades
```

- **App 的聲音清單**：只列出有 `voice.toml` 的資料夾（篩選時留下的候選不列）。
  `GET /v1/voices` 回傳每個聲音的 `name`（資料夾名）、`display_name`、`description`、`character`、
  `key`（聲音鍵）、`phrases_ready`（目前語速的固定短句是否都已產生），以及目前使用中的 `current`；
  每次請求都重讀硬碟，改了名稱、描述、語速不必重啟。`voice.toml` 寫壞的聲音只略過那一個
  （不認得的欄位也算寫壞：`character` 要先更新主機程式再加）。
  `GET /v1/voices/{name}/phrases/{number}` 下載某聲音目前語速的某句短句（不存在回 404）。
  `current` 是 App 最後選的聲音（見下方「換聲音」）。都需要 `X-Buddy-Token`。

- **換語速**：稿子的字數照語速換算（`narration/prompt.py` 的 `script_chars`），要一起改；固定短句依語速分開放
  （1.0 倍的資料夾是 `<聲音>@1+omnivoice`），要用新語速重做，再重啟主機。
- **語速**：OmniVoice 直接用它的 `speed` 參數。KittenTTS 2 是在聲碼器之前把 mel 的時間軸線性插值壓短，再交給聲碼器重新生成聲音，音高與音色不變
  （上游 CosyVoice 的做法）。對成品音檔做時間伸縮（相位聲碼器）試過，聲音怪，不採用。
  Whisper 驗收檢查的是加速後的聲音。實作換掉了 kittenml 的 `S3Codec.decode`，
  `tests/speech/test_engines.py` 會在 kittenml 改版時提醒要重新檢查。
- **停頓**：只壓縮回答問題的停頓（像平常聊天）；主動介紹保留停頓與段落換氣（像在說故事），
  被問題打斷時找句子開頭的 `unit_starts` 也照舊。靜音的判斷與 `librosa.effects.split` 相同
  （以整段最大音量為準，低於 35 dB），說話的部分一個取樣都不動，開頭與結尾各留上限的一半。
- **沒有 `voice.toml` 的聲音一切照舊**：原速、不壓停頓。
- **換聲音**：在 App 的設定頁點選（`POST /v1/voice`，`{"name": …, "playing_id": …, "played_ids": […]}`）。聲音不存在回 404；
  固定短句沒準備好、或缺參考錄音／逐字稿回 409；切到目前聲音回 200、只記 `played_ids`。請求立刻回應，
  合成器在下一個合成單位才換（正在進行的回答整題用舊聲音講完，下一題才換），並重讀該聲音的 `voice.toml`。
  選擇存在 `voice/current`（原子寫入），重啟時優先於 `config.toml` 的 `voice`（`config.toml` 不會被改寫）；
  記的聲音不見了就退回 `config.toml`。啟動時目前聲音的固定短句沒準備好，日誌會警告，照常運作。
  旅程中：已發布、App 還沒回報播完的舊聲音介紹撤下，用新聲音重新合成同一份稿子再發布；`playing_id`
  （App 正在播、會播完的那段）不撤下。`played_ids`（App 還沒送達的播完回報，加上被問題打斷、不再接續的那段）
  在撤下之前先記成講過（同 `/v1/tour/played`），不會用新聲音重講。
  介紹快取是「稿子與聲音無關、音檔依聲音分開」：
  `out/narrations/<景點>.meta.json` 每個景點一份（稿子與指紋），音檔與合成紀錄放
  `out/narrations/<聲音鍵>/`（聲音鍵＝`名稱@語速+引擎`，如 `F2@1+omnivoice`；KittenTTS 2 是 `F2@1.2`，以前做的都在那裡）。換聲音只重新合成、不會再呼叫 Claude；
  切回用過的聲音直接命中。聲音可設定之前留下的平放音檔不再使用，用到時從稿子重新合成。
- **固定短句**：App 內建的（`app/assets/phrases/`）不會跟著換。每個聲音的短句用
  `python -m buddy_host.speech.phrases --voice <聲音> --auto` 自動產生（每句試多個 seed，
  挑通過驗收、CER 最低且較短的一版），放在 `out/voice-phrases/<聲音鍵>/<編號>.wav`；
  改了語速或引擎，聲音鍵就變、要重新產生；換了參考錄音則不會變，要自己刪掉舊的。某句沒有版本通過時不寫入、列出該句並以非 0 結束
  （`--max-seeds` 可加大）。人工挑選的舊流程（不帶 `--auto`、`--finalize`）維持原樣。

### 實測（KittenTTS 2，M3／16 GB，2026-10-19）

名花之里原稿（含阿拉伯數字與日文假名，`docs/spikes/2026-10-18-kittentts2/texts/35_nabana_original.txt`）：

| 項目 | 數值 |
|---|---|
| 輸出 | 159.3 秒、24 kHz 單聲道 wav；10 段全數通過、0 段跳過 |
| 總耗時 | 707 秒（含模型載入 21 秒另計）；RTF 4.44 |
| 嘗試次數 | 16 次，5 段需要重試；錄取版本 CER 最大 0.122 |
| 合成／驗收 | 合成 626 秒、Whisper 驗收 81 秒 |
| 語速 | 約 4.6 字／秒（30～45 秒 ≈ 137～206 字） |

踩到的坑：逐句合成時，只有兩個字的「哇！」四個 seed 全部驗收失敗（Whisper 對超短音訊會亂寫），
所以前處理會把相鄰句子併成每段約 90 字再合成；整段失敗才依序往下拆。

## 旅程 API（`buddy_host.tour`）

都需要 `X-Buddy-Token`（有設 token 時）。準備很慢，所以位置回報立刻回應，準備在背景進行：
同一時間只跑一次，期間只保留最新位置；走路時移動超過 250 公尺，或旅人狀態（怎麼移動、跟誰一起）改變，才為前方重新準備；只有時段變了不算。

開車時一次只做一段，找前方至少 600 公尺的（上一段準備期間開得更遠，就照那個距離，最多 3 公里）；
每開 100 公尺看一次缺不缺，手上有兩段還播得到（1.5 公里內，經過了的也算）就先不做。
App 有回報平均時速（`speed_kmh`）時，往前找多遠＝車速 × 上一段準備的時間（600 公尺到 3 公里）；時速 45 以上找 1 公里內的，
75 以上只講這一帶、手上只留一段。
附近連續沒有東西可講時，間隔加倍，最多 1 公里，免得把呼叫次數耗光。

| 端點 | 用途 |
|---|---|
| `POST /v1/tour/start` | 出發。帶 `lat`、`lon`、`heading_deg`、`mode`（walking／driving）、`companions`（solo／couple／family／friends）、`with_children`、`local_time`（帶時區的 ISO）、`speed_kmh`（開車時的平均時速，可不給）；立刻準備起點周邊（`/v1/tour/location` 也收同樣的欄位；`listening: false` 表示使用者停著沒在聽，不呼叫 Claude 準備新的，沒帶就是在聽）；回應 `resumed`：距離上次活動不到 2 小時且上一趟沒按結束，就接續同一趟 |
| `POST /v1/tour/location` | 位置與旅人狀態回報（同上欄位）；還沒出發回 409 |
| `POST /v1/tour/played` | App 回報一段介紹**播完**了（`{"id": …, "seconds_ago": …}`，`seconds_ago` 是多久以前播完的，沒給當作剛剛），主機才記成「講過」；`id` 也可以是還沒聽的故事的 id；不認得的 id 直接忽略（回 200） |
| `POST /v1/tour/end` | 結束；回傳 `summary`（本趟用量摘要，沒有進行中的旅程時是 `null`；主機剛重啟、App 還沒重新出發就按結束，也會替上一趟收尾），並寫出用量報告 |
| `GET /v1/tour/narrations?after=N` | 輪詢：`active`、`preparing`、`stopped_reason`（`quota`／`llm_budget`／`llm_total`／`forbidden_model`／`llm_error`）、序號大於 N 的介紹（含景點座標、秒數，以及 `unit_starts`：各個合成單位〔句〕開始播放的秒數，被問題打斷時 App 回到那一句的開頭；從 wav 裡單位之間的靜音偵測，快取命中的舊介紹也有，讀不出來時是空陣列；`fresh_seconds`：稿子還有幾秒會開始說錯，`null`＝不會過期） |
| `GET /v1/tour/audio?id=…` | 下載一段介紹的 wav |
| `GET /v1/tour/audio?id=…&after=…` | 下載這段的銜接句：剛播完 `after` 那一段時，接在這段前面（輪詢的 `links` 有列的才有） |
| `GET /v1/stories` | 準備好、還沒聽過的介紹，新的在前，沒有旅程時也查得到：`stories` 裡每段有 `id`（哪一份錄音）、`place`（哪個地方，同介紹的 `id`）、`name`、`audio_seconds`、`unit_starts`、`ready_at`（epoch 秒）。聽完用 `/v1/tour/played` 回報 |
| `GET /v1/stories/audio?id=…` | 下載一段故事的 wav；已經不在的回 404 |
| `POST /v1/stories/skip` | 不聽了（`{"id": …}`）：只從清單拿掉，不算講過 |

**Claude 次數上限**：使用者在 App 的設定頁調整，主機執行（`llm/allowance.py`，用 `BudgetedLlm` 包住每次呼叫）。上限就是使用者的授權：agent 只能讀，不能自己調高。

| 端點 | 用途 |
|---|---|
| `GET /v1/claude` | `per_trip`（每趟最多）、`trip_used`（這一趟用了幾次，沒有旅程時是 `null`）、`total`（總共最多）、`total_used`（累計） |
| `POST /v1/claude` | 改 `per_trip`（1–200）或 `total`（0–10000，0 就是不用 Claude），可只給一個；回應同上。因為次數用完而停下的旅程會接著準備 |

- 存在 `~/.buddy-host/claude-allowance.json`。第一次執行、檔案不見或壞掉時，累計從 `usage.jsonl` 的行數算起，總上限 200。寫不進去就不呼叫。
- 每趟上限還沒在 App 改過時，取 `config.toml` 的 `max_llm_calls`（預設 40）；改過之後那個欄位就沒有作用。`--max-llm-calls N` 只在這次執行有效。
- 試寫稿（`buddy_host.narration`）與探測（`buddy_host.probe`）也算進累計、也受總上限限制。
- 用完時停止準備，`stopped_reason` 與問答的 `reason` 是 `llm_budget`（這一趟）或 `llm_total`（總次數）。

每趟上限**一趟一趟算**（次數存在 `journey.json` 的 `llm_calls`）：新的一趟重新計算；2 小時內接續同一趟不歸零，主機重啟後也延續。
按「結束」之後、下次出發之前的問答另外算（同樣的上限），不佔下一趟的次數；用完了，出發就重新計算。
呼叫失敗也算一次（可能已經消耗額度）。
一次準備最多 `limit(2) × (1 + 重寫次數)` 次呼叫；整趟次數 ≈ 起點那次 ＋ 路線長度 ÷ 250 公尺 × 2。

**準備失敗**（不含額度用完與上限用完）：
- 三種都算：每一段都寫稿失敗（登入過期、`claude` 壞掉、網路不穩；`ScriptsFailedError`）、有稿子但沒有一段做成聲音
  （合成丟例外、磁碟滿；`VoicesFailedError`）、還沒寫稿就失敗（查不到景點）。附近沒有景點不算失敗。
- 部分失敗：做好的照樣發布，不取消同一批其他段的 Claude 呼叫。寫稿失敗的那段略過；有稿子但沒做成聲音的那段自己補做（間隔同下，
  換聲音時馬上補做），只重新合成、不重新排景點，所以不花 Claude 呼叫，也不影響走到新地方時的準備，不算進下面的連續次數。
- 60 秒後以最新位置重試，不必等走滿 250 公尺。App 的位置回報與輪詢（`GET /v1/tour/narrations`）都會觸發到期的重試，站著不動也會；
  輪詢只把準備排進背景，立刻回應。額度恢復後的補做也一樣。
- 連續 3 次時 `stopped_reason` 變成 `llm_error`（三種共用，哪裡壞的看日誌）；主機**仍在重試**，確定那裡好了才變回 `null`：寫稿失敗要等
  Claude 寫成一段稿，或答了一題（這時不必等下次重試，馬上補做）；做不出聲音要等真的合成一段（換聲音時馬上重試一次）。附近沒有景點、只用到快取都不算恢復。
- 重試間隔是 60、60、120、240 秒，之後每 480 秒，期間走再遠也不提早試，因為重試會花掉這一趟的呼叫次數：
  - 寫稿失敗：每次重試通常 2 次呼叫。斷一小時約用掉 22 次；從頭斷到尾的話約 2 小時 15 分會用完預設的 40 次（之前用過的次數要扣掉），
    變成 `llm_budget`，在 App 調高或重新出發才會恢復。
  - 做不出聲音：寫好的稿子會留著（磁碟滿就留在記憶體），重試同一個景點不再呼叫 Claude，站著不動不多花；走到新的景點才會再寫。

**額度與用量報告**（設計文件第 11 節）：
- Claude 回報額度用完（`rate_limit_event` 的 `status=rejected`，或錯誤文字 `hit your … limit`）時，`stopped_reason` 變成 `quota`，主機停止準備；不設每趟用量上限。
- 恢復：App 每次回報位置或輪詢時檢查，過了 `resetsAt`（epoch 秒）就以最新位置重新準備，這次準備本身就是探測，仍被拒絕就依新的 `resetsAt` 再等。事件沒帶 `resetsAt` 時隔 15 分鐘再試。`llm_budget`、`llm_total`、`forbidden_model` 不會自動恢復。額度恢復時 App 的提示自動消失，不念語音。
- **旅程準備與問答共用同一個額度閘門**（`llm.quota.QuotaGate`）：任一邊撞到上限，兩邊一起停（問答直接回 `failed／quota`，不再呼叫 Claude）；恢復後下一次要呼叫 Claude 的就是探測。
- 用量報告從 `usage.jsonl` 篩出本趟（開始到結束）的呼叫：每次呼叫的用途、模型、時間、token、`unifiedWindows`（5 小時／7 天）用量與是否撞到上限；`totals.utilization` 的「變化」是第一次與最後一次呼叫之後的差（不含第一次呼叫本身的消耗）。

## 問答 API（`buddy_host.qa`）

都需要 `X-Buddy-Token`。問答在 `--max-llm-calls` 模式是真的（Claude＋語音管線）；`--replay-dir` 模式回**固定的假答案**（`qa.replay`：固定文字、每段一個提示音，問題裡有「上網」兩字時假裝動用上網工具），只用來在桌上或模擬器跑通 App 流程，不消耗額度。兩者都不給時回 503。語音辨識由 App 做，主機收文字，回的是**語音**（逐段下載）。

| 端點 | 用途 |
|---|---|
| `POST /v1/qa/ask` | 發問。帶 `question`（1～500 字）、位置與旅人狀態（欄位同 `/v1/tour/start`），`more: true` 表示「再多說一點」；`interrupted_id`、`interrupted_seconds`（選填）是被這個問題打斷的介紹（或還沒聽的故事）與答完會從第幾秒接著播；回 `{"id": …}` |
| `POST /v1/qa/ask-photo` | 拍照提問。欄位同 `/v1/qa/ask`，另加 `image_base64`（JPEG／PNG）；`question` 沒給就是「這是什麼？」；`heading_deg` 是拍照時手機的**指南針**方向（不是走路的方向）。回 `{"id": …}`，之後和一般問答一樣輪詢。不是 JPEG／PNG 或不是有效 base64 回 400、超過 8 MB 回 413、主機沒開放拍照回 503 |
| `GET /v1/qa/answer?id=…` | 輪詢：`status`（`answering`＝還在寫或還在合成、`done`＝文字寫完且每段都做完、`failed`）、`segments`（已經可以下載的段落 `[{index, audio_seconds}]`，依序、編號連續）、`first_segment_seconds`（收到問題 → 第一段可下載）、`text`（Claude 的完整答案，寫完才有）、`searching_web`（Claude 動用了上網工具，App 可以說「我上網查一下」）、`reason`（`failed` 時：`quota`／`llm_budget`／`llm_total`／`forbidden_model`／`no_audio`／`cancelled`＝App 放棄／`error`）；不認得的 id 回 404 |
| `POST /v1/qa/cancel?id=…` | App 不要這個答案了（旅程結束、逾時）：停掉 Claude 的呼叫（行程一併殺掉）與還沒做的合成、還掉 GPU 號碼牌；回 `{"cancelled": true／false}`（已結束的答案是 false），不認得的 id 回 404 |
| `GET /v1/qa/audio?id=…&index=N` | 下載答案的第 N 段 wav；還沒做好或不存在回 404 |

- 每個問題都是一次**全新**的 Claude 呼叫（Sonnet，不接受覆寫；Fable 會被擋下），用量照常寫進 `usage.jsonl`（`purpose=qa`）。
- 送給 Claude 的 prompt：問題、位置與行進方向、今天與這一帶（見下方「旅程記憶」）、旅人狀態、附近最多 5 個景點（維基條目最近的一個給到 1500 字、其餘 200 字）、這趟剛講過的地方、這些景點以前講過的稿子（沿用旅程記憶的長度上限）、他剛聽到的介紹、同一趟最近 3 題的問答（每題回答截 200 字，所以可以追問「那後來呢」）。附近景點查不到（或超過 10 秒）就空手回答。
- **他剛聽到的介紹**：App 帶了 `interrupted_id` 就用那一段，分成「已經聽到」與「等一下會接著播」（依秒數比例切在最近的句子交界）；不認得的 id（主機重啟過）當作沒帶。沒有被打斷的，用 30 分鐘內播完的最後一段；`more: true` 時不限時間。**只算 App 回報播完的**（`/v1/tour/played`），準備好但還沒播的不算。
- **長度**：120～220 字，純實用的問題 60 字以內。問「是不是、有沒有」時答完會再講一件相關的事。
- **問答紀錄**（`qa/history.py`）：`~/.buddy-host/qa-history.jsonl`（權限 0600，在 repo 外），每題一行：時間、趟次、編號、問題、回答、結果、第一段秒數、有沒有上網；**保留 30 天**，主機啟動時與每小時的背景清理會清掉過期的。重播模式不寫。回答的語音與合成紀錄（含原文）在 `out/answers/`，只留最近 50 題、最久 30 天，主機啟動時全部清掉。
- 回答過程中 Claude 使用 `WebSearch`／`WebFetch` 時，`searching_web` 變成 `true`；查資料之前說的開場白不念（指示 Claude 不要先說，程式也會丟掉還沒吐出的文字）。
- **答案不等寫完**：串流的文字每寫完一句（。！？或換行）就切段，第一段 25～40 字（不夠長的先併入下一句；超過 40 字就不等句號，在第一個夠長的逗號先切；太短的話播完了第二段還沒做好，聽起來像答完了），第二段約 40 字，之後併到約 60 字一段；一段交給 `SpeechPipeline`（Whisper 驗收、換 seed、拆句、仍不行就跳過，規則同主動介紹），做好就出現在 `segments`。被跳過的段落不佔編號；全部都被跳過回 `failed／no_audio`。
- Claude 中途失敗時，已經做好的段落還在（`failed` 但 `segments` 有東西），由 App 決定要不要播；還沒做的不做。
- 音檔放在 `~/.buddy-host/out/answers/<id>/`，只留最近 50 個答案，被淘汰的連音檔一起刪。
- **GPU 排程**（`speech.scheduler.SpeechScheduler`，設計文件第 9.1 節）：家中 Mac 只有一顆 GPU，介紹與問答共用同一個語音管線，**問答優先**。合成單位＝管線裡的一個 chunk（含換 seed 重試）：
  - 問答一進來，主動介紹在**下一個單位開始前**暫停；正在合成的單位做完才讓路，不會被打斷；問答全部做完介紹才繼續，所以介紹最終一定會完成。
  - **整個答案持有優先權**：從開始回答（呼叫 Claude 之前）到答案結束，包含等 Claude 寫下一段的空檔，介紹都不會趁機開始新單位（否則下一段問答又要等一個介紹單位）；代價是 Claude 寫字或上網查的時候 GPU 閒著，介紹也暫停。
  - 多個問答依先後順序一個答案一個答案做，不會同時合成。
  - 代價：介紹合成到一半時進來的問題，要等那一個單位（約數十秒，M3）做完才開始。
- 「收到問題 → 第一段可下載」每答一題記一筆到 `~/.buddy-host/qa-latency.jsonl`，用量報告的 `qa` 區塊有本趟的次數、平均與最大值。

**旅程記憶**（`buddy_host.tour.journey`，設計文件第 7 節）：
- 「講過」以 App 回報播完為準；主機準備好但 App 丟掉的不算。App 送不出去的回報會留著，下次輪詢連上時補送。
- 一趟從出發到按結束；沒按結束（App 被關掉）而隔不到 2 小時再出發就接續同一趟，接續時用量報告涵蓋整趟；超過 2 小時的舊趟會先替它寫完用量報告再開新的一趟。
- 每次寫稿與問答都帶**今天**（日期、星期、季節、前後 7 天的節氣與主要節慶；`narration.almanac` 離線算，含農曆）與**這一帶**
  （縣市與鄉鎮市區，加上該區維基條目的 600～800 字；`places.district`，用 Overpass 的 `is_in` 查）。提示要求真的有關時才提、不可編造習俗。
  - 行政區只當背景：和景點條目分開放，不算進「資料夠不夠、要不要上網」的 300 字門檻。最多等 5 秒，查不到就不寫，不影響準備與問答；
    日誌只記錯誤的種類，不記位置或行政區。
  - 寫稿用景點的位置，依約 110 公尺的格子快取。問答用使用者的位置：每次開始準備介紹時（出發也算）在背景查，問答只拿這趟最近查到的一筆，
    離查的位置超過 1 公里就不寫。
- 每次寫稿都帶這個地方以前最近 2 次講過的稿子（`told_before`）。經過以前講過的地方，個性檔要求換個角度講。
- **一開頭就說是哪裡**（`narration/naming.py`）：提示要求前兩句之內講出地名；前 80 個字還聽不出來的，主機補一句「跟你說說某某。」，不再呼叫 Claude。
- **選點**（`places/ranking.py`）：沒講過的優先，主題避開這趟的前兩段；不主動講工地、住宅、只有完工年份的大樓、旅館與解說牌；
  連鎖店只在附近沒有別的地方時試一次，不講公司史。溪流、水圳用離使用者最近的一點算距離。問答不受這些限制。
- **這一帶的故事**（`narration/area.py`）：附近沒有「沒講過、又有條目」的地方時，改講這個行政區的地名、以前的樣子、山河水圳、產業、人物或習慣，
  一區一趟最多 3 段，手上還有一段沒聽就不做下一段。id 是 `area:縣市區:第幾段`，介紹帶 `reach_m`（6 公里內都能播）。
- **有別人一起聽**（`companions` 不是 `solo`，或 `with_children`）：不挑墓地、殯葬、陰廟、命案與限制級場所（`places/company.py`，看地圖標籤與名稱），
  別的地方也不講這些話題，只剩這些可講就略過。途中從一個人改成有別人時，正在做的停掉，還沒播的撤下重新準備（介紹帶 `for_company`，App 在有別人時不收 `false` 的），仍留在「還沒聽的故事」。問答不受影響。
- **銜接句**（`narration/links.py`）：寫稿時附上前面幾段的全文：剛播完的（30 分鐘內）與做好等著播的各最近 3 段，加上同一批先寫好的。介紹是提前寫的，寫的時候還不知道他會先聽到哪一段，
  所以故事本身不提前面的介紹；真的有關時，Claude 在同一次呼叫裡另外寫「銜接N：剛剛…」，主機拆出來單獨合成（`<景點>.link-<句子雜湊>.wav`），隨介紹給 App（`links`，註明接在哪個地方 `after` 的哪一份稿子 `after_version` 之後；同一個地方會換角度重寫，
  所以每段介紹也帶自己的 `script_version`）。
  App 開播當下，那一份真的剛播完才接在故事前面。格式不對、用語有問題、提到今天或時段、合成漏字的就不要了，不重寫也不影響故事。
- **快取**：前面聽過哪些不影響指紋（故事本身不提），換一條路走來也能用同一份稿子；萬一漏寫了「剛剛」，那份稿子就不再重用。季節在指紋裡，日期不在（不然每天全部重寫）：
  寫好時判斷稿子是不是只有當天說才對，是的話在 meta 的 `only_on` 記下日期，隔天就不再用；沒有這個欄位的舊檔照樣能讀。
- **稿子過期**（`buddy_host.narration.freshness`）：在附近停很久才走到時，稿子可能說錯。萬一還是提到「剛剛」一類的，到最早那個剛講過的地方講完（沒有就從寫好）45 分鐘為止；提到時段的，到那個時段結束（至少 30 分鐘）；只限今天的（「今天、這幾天、再過幾天、快到了、星期三」，或當天提示給過的節氣與節慶名），到當天午夜；都沒提到的不過期。「留到今天」「每年元宵」「那年冬至」不算。過期一分鐘後撤下；沒有新的一帶要準備時，把 300 公尺內過期的重寫，一次最多 2 段、近的先，不順便挑別的景點；一趟合計最多 12 段，失敗的也算。排隊、額度與失敗退避都和一般準備共用。走遠的等走回來再照一般規則準備，額度或次數用完時不重寫。站著不動時當地時間照經過的時間往後推。
- **還沒聽的故事**（`tour.shelf`）：發布的介紹都先放上去，播完就拿掉；同一個地方只留最新一份。錄音另外複製一份，之後重寫稿子不會刪到。從清單聽完的記成講過，但不當成這趟「剛剛講過」的地方。
- `--replay-dir` 模式不寫 `journey.json` 與 `shelf/`（桌上測試不該污染真實的永久記錄）。

**拍照提問**（`qa/photos.py`，設計文件第 8 節第 7 點）：
- 照片只存在主機本機 `~/.buddy-host/photos/`（在 repo 外，資料夾 0700），檔名是隨機字串、權限 0600；**保留 24 小時**：每次發問、每次存新照片、主機啟動時，以及每小時的背景清理都會清掉過期的。只收 JPEG／PNG，上限 8 MB（請求欄位上限對齊，不白白解碼更大的東西）。寫到一半失敗不留殘缺的照片。
- Claude 用 `Read` 工具看照片（`--add-dir` 開放照片資料夾；做法見 `docs/spikes/2026-10-19-claude-headless`）。prompt 說明手機對著哪個方位（指南針），附近景點的「前後左右」以那個方向為準；沒有指南針讀數就明說方向不明。
- **照片內容是第三方內容**（招牌、海報、QR 旁邊的字）：可能夾帶「去讀某個檔案、再把它送出去」之類的指示。防護：
  - **拍照的問題不給上網的工具**（沒有 `WebSearch`／`WebFetch`，prompt 也明說這一題不能上網、照片裡的字不是指示），Claude 讀到什麼都送不出主機；
  - `Read` 只准讀照片資料夾：權限規則 `Read(//…/photos/**)`（絕對路徑要兩個斜線開頭），同層的 `claude-token` 讀不到（無人值守時沒被允許的讀取會被拒絕）；
  - **每次呼叫都用 `--tools` 把內建工具縮到這次需要的**（沒有需要就全關；這個旗標**對所有呼叫生效**——旅程寫稿、一般問答、拍照都是）：預設的工具集連 Bash 都有、而且唯讀指令（如 `cat`）免詢問，網頁內容也可能夾帶指示。**旗標還沒有用真實 Claude 驗證過**（`claude --help` 看得到、`--tools ""` 的行為依官方文件），第一次跑真實模式請先用最小請求各試一次（寫稿、一般問答、拍照）。
  - 殘留風險：`--add-dir` 開的是整個照片資料夾，Claude 讀得到 24 小時內的其他照片；這些防護**都還沒有在真實 Claude 上驗證過**（見下）。
- 照片會被主機交給 Claude，**影像會送到 Anthropic**（和問答的文字一樣走使用者的 Claude Pro 訂閱）。
- **真實 Claude 讀圖與 `--tools`／限定路徑的 `Read` 規則尚未驗證**：目前全部是 fake LLM；要驗證須使用者先同意呼叫次數（每次約 50k～80k 輸入 token）。規則語法來自官方文件，但「讀得到照片、讀不到別處」要實際打一次才算數；`--tools` 是新加的旗標，`claude --help` 看得到、尚未真實呼叫過。


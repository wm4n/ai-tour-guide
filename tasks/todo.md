## Review - Background Tour Playback

- Design: `docs/superpowers/specs/2026-06-11-background-tour-playback-design.md`
- Plan: `docs/superpowers/plans/2026-06-11-background-tour-playback.md`
- OpenSpec change: `openspec/changes/background-tour-playback`
- Verification:
  - `cd flutter_app && flutter analyze`
  - `cd flutter_app && flutter test test/unit/settings_provider_test.dart`
  - `cd flutter_app && flutter test test/unit/tour_playback_queue_provider_test.dart`
  - `cd flutter_app && flutter test test/unit/trigger_provider_test.dart`
  - `cd flutter_app && flutter test test/unit/session_provider_test.dart`
  - `cd flutter_app && flutter test test/unit/narration_provider_test.dart`
  - `cd flutter_app && flutter test test/unit/notification_service_test.dart`
  - `cd flutter_app && flutter test test/widget/narration_mini_bar_test.dart`
  - `cd flutter_app && flutter test test/widget/narration_sheet_test.dart`
  - `cd flutter_app && flutter test test/widget/settings_screen_test.dart`
- Manual Android verification still required on a device for locked-screen background playback, foreground service notification coexistence, and media controls.

## Review - Android Desugaring Build Fix

- Fixed `:app:checkDebugAarMetadata` failure from `flutter_local_notifications` by enabling core library desugaring in `flutter_app/android/app/build.gradle.kts`.
- Verification:
  - `cd flutter_app && flutter build apk --debug --dart-define-from-file=dart_defines/dev.json`

## Review - Android Geolocator Wake Lock Permission Fix

- Fixed geolocator background updates failing to open the Android event stream because `ForegroundNotificationConfig(enableWakeLock: true)` requires `android.permission.WAKE_LOCK`.
- Updated `openspec/specs/background-location/spec.md` so the background location manifest contract includes `WAKE_LOCK`.
- Verification:
  - `cd flutter_app && flutter test test/unit/android_manifest_test.dart`
  - `cd flutter_app && flutter analyze`
  - `cd flutter_app && flutter build apk --debug --dart-define-from-file=dart_defines/dev.json`

## Review - v2 第一階段（`/implement`，issue #1，2026-10-19）

範圍：不需要人類介入就能完成的 `ready-for-agent` 票（#2 → #3、#4 → #6、#16），#5 只產生候選並等挑選。
分支 `feat/v2-buddy-tour`；已通過機密掃描並 push（2026-10-19）。

### 狀態
| 票 | 狀態 | 備註 |
|---|---|---|
| #2 專案骨架 | 已關閉 | 實機（Tailscale）尚未驗證，留給 #15 |
| #3 Claude Code 介接層 | 已關閉 | 冷啟動約 3 秒、可讀圖、可呼叫本機 MCP；`utilization` 在 `unifiedWindows` 底下；每次新對話約 25k 輸入 token |
| #4 語音管線 | 已關閉 | 名花之里原稿 159 秒、10 段全過、RTF 4.44 |
| #16 語助詞 | 已關閉 | CER 量不出粵語腔；啊／喔／吧／一下下仍避免，待人耳確認 |
| #5 固定短句 | 已關閉 | 6 句（5、8 已取消）挑好並裁好；App 播放機制完成 |
| #6 景點準備 | 已關閉 | 真實執行完成；問題已修；開場句：城隍廟驗證通過，李臨秋故居以個性規則預防、尚未用真實 Claude 重寫驗證 |

### 使用者已同意／已決定（不要重問）
- Haiku 4 次（#3 探測）：已用完。Sonnet 2 次（#6 真實執行）：已用完；之後任何 Claude 呼叫都要重新取得同意
- 開場句驗收不過：選 **A**（多試 seed，不呼叫 Claude）
- 固定短句 5（額度用完）改成畫面提示、8（恢復）改成自動繼續，**都不念**；剩 6 句
- 挑選：1→seed42、2→seed42、3→seed99、4→seed42、6→seed2026、7→seed1234；成品在 `~/.buddy-host/out/phrases-final/`，**不入 repo**（公眾人物聲音的複製），用 `scripts/install-phrases.sh` 複製進 `app/assets/phrases/`（被 git 忽略）
- 用語：做兩岸用語詞表並由程式檢查（`host/config/taiwan_terms.json`）；固定短句的用語建議已貼在 #5，使用者回覆「不用念」所以不再改字
- Push：**先掃描機密再 push**（掃描方式：整段 `git log -p 86636e9..HEAD -- . ':!legacy'` 找 token／IP／ts.net／/Users/，再用真實 token 與參考逐字稿反向比對整個歷史，只輸出計數）

### 待辦
1. 使用者聽 `~/.buddy-host/out/narrations-fixed/`（接縫套了新裁切）確認接縫雜音是否消失；以及 `~/.buddy-host/out/particles-listen/` 確認啊／喔／吧／一下下的口音
2. 下次取得 Claude 授權時，重寫李臨秋故居稿子，驗證新規則（第一句不以專有名詞開頭）讓開場句通過
3. 記憶體：#6 的結論不是乾淨量測（基準已用 13 GB、swap 峰值 23 GB），乾淨環境與 M6 要重量

### 試聽回饋後的調整（2026-10-19～20）
- 評分：88 → **90**（朋友式口吻稿＋段落停頓＋差一點就收下）。使用者說「講得真的不錯了」，偶爾字音不準可接受
- 做了：段落停頓（空行 1.0 秒、單位接縫 0.45 秒）、旅人即時狀態 `TravelerContext`、個性檔朋友式口吻、同音字統一（隍／黃、它／他）、差一點就收下（`approx_cer` 0.10、`leaf_approx_cer` 0.25）
- 不採用：KittenTTS 2 的 `<pause>`／`[情緒]`／`(((強調)))`（`docs/spikes/2026-10-19-tags/`）；虛構「朋友來過」
- Claude 用量：Sonnet 5.5 共 3 次（城隍廟：走路獨自、帶小朋友、開車），使用者已同意「可以測試幾次」，**之後的呼叫仍要先講次數**
- 待辦：問答模式（放寬重試）先不做，使用者聽完再說；開車時是否縮短目標秒數：使用者說不用；稿子事實核對：目前只是測試語音，**不需要**（使用者 2026-10-20 確認），正式給人用之前再做；App 要在哪裡選同行者留給 #7

### 下一步：#7（第二階段起點，2026-10-20）
- 使用者要在 `/clear` 後輸入 `/implement #7`（`/implement` 只能由使用者輸入，我不能用 Skill 工具啟動）
- 先讀：issue #7、設計文件第 6.1.1、7、13 節、本節、`app/lib/host/host_connection.dart`、`host/src/buddy_host/narration/{preparer,traveler}.py`
- 主機端已就緒：`AreaPreparer.prepare(location, traveler=TravelerContext(...))`；App 端要新做：位置與即時狀態回報、主機通知、下載播放、時機規則（兩段至少隔 3 分鐘）
- 需要同意才能做：真實 Claude 呼叫（先講次數）、實機（#8）；模擬器 GPX 路線要放進 repo
- 品質基準：語音約 90 分，不必追求完美；停頓、朋友式口吻、`approx` 規則都已完成

### #7 App 走一趟（`/implement #7`，2026-10-20）

做了：
- 主機：`/v1/tour/{start,location,end}`、輪詢 `/v1/tour/narrations?after=`、下載 `/v1/tour/audio?id=`；`TourSession`（同時只準備一次、期間只留最新位置、移動 250 公尺或旅人狀態改變才重準備）；`BudgetedLlm` 硬上限（`--max-llm-calls`）；`ReplayPreparer`（`--replay-dir`，不呼叫 Claude）；`PreparedNarration` 帶座標
- App：`PlaybackPolicy`（150 公尺內、間隔 3 分鐘可用 `MIN_GAP_SECONDS` 調整、暫停／播放中不開始、走遠 500 公尺或放 30 分鐘就丟）、`TourController`、自己用前後定位點算方向、duck＋播完釋放 audio session、耳機鍵＝暫停／恢復主動介紹、出發前選旅人狀態、Info.plist 背景定位與音訊
- `scripts/gpx/dadaocheng-to-bangka.gpx`（霞海城隍廟→龍山寺，3.0 公里，OSM 步行路網）、`scripts/play-gpx.sh`、`app/integration_test/tour_flow_test.dart`

驗證：host 369 項、app 102 項、ruff／analyze 乾淨。模擬器（乾淨的 iPhone 16／iOS 18.6，已刪除）以重播模式實跑：出發→主機通知→下載→自動播出「台北霞海城隍廟」；1 分鐘內位置回報 5 次。

**還沒驗證（誠實列出）**
- 驗收「整趟至少 3 段」「兩段間隔 ≥ 3 分鐘」的真實一趟：需要 Claude 呼叫，**尚未取得授權**。預估：起點 1 次準備 ＋ 約 12 次重準備（3 公里 ÷ 250 公尺）＝ 最多約 13 次 × 每次最多 2 景點（快取命中不重寫）≈ 最多 26 次 Sonnet；建議 `--max-llm-calls 10` 先跑。M3 合成很慢（單段數分鐘），GPX 要用 `--speed 1.4`（約 36 分鐘）而不是快轉；跑之前先確認沒有其他大型程式
- 耳機／鎖定畫面暫停鍵、duck 其他 App 的實際聽感、鎖定畫面時的背景定位與播放、`TourAudioHandler` 在「沒有音訊在播」時 iOS 是否仍把遙控鍵交給 App：模擬器沒有耳機鍵，留給 #8 實機
- 「額度用完」只在畫面提示；連不上主機時播固定短句 6、自動繼續：不在 #7 範圍，未做
- 準備中途按「結束」：`asyncio.to_thread` 裡的合成無法取消，舊的合成會跑完（GPU 短暫被占用）

**真實模擬跑（2026-10-20 02:36，使用者同意 Claude 上限 10 次，實際用 2 次 Sonnet）— 未達「整趟 3 段」**
- 路線以 1.4 公尺/秒播放，M3 在 swap 吃緊（已用 17 GB）下，起點周邊兩段（約 105 秒音檔）合成花 21、29 分鐘；第一段 02:57 好、整批 03:05 才通知，人早已走到艋舺附近，兩段都被「走遠 500 公尺」規則丟棄（規則正常運作）
- 結論：**在這台機器目前的狀態下，準備速度（約 10～15 分鐘一段）趕不上步行**，與設計文件 §16「M3 撐不住就等 M6 驗收」一致。修了「做好一段通知一段」（`on_ready`），但不能解決合成本身的速度
- **使用者決定（2026-10-20）：選③，「整趟 3 段」留到 M6 再驗**；#7 其餘驗收條件已完成。以下為當時列的選項：①先重開機清 swap，關掉大型程式後再跑（乾淨環境 RTF 約 4～5，一段約 4 分鐘），②把 GPX 速度降到 0.3～0.5 公尺/秒當桌上驗證（驗證流程，不是真實速度），③等 M6。快取裡已有這次的兩段（`~/.buddy-host/out/narrations/osm_way_*`），同一旅人狀態再跑會直接命中、不耗 Claude

`/code-review` 後已修：暫停時沒釋放 audio session（其他 App 一直被壓低）、載入音檔期間按暫停會照播、準備失敗後 250 公尺內不重試（改為冷卻 60 秒後重試）、用不到的 `narrating` 參數。
審查指出但**刻意不改**（之後視實測再決定）：
- 額度（`quota`）停止後不會自動恢復，只能結束再出發；設計文件 §11 的 `resetsAt` 自動繼續不在 #7 範圍
- App 以 500 公尺丟棄過期介紹，開車或準備太久時景點到貨已走遠會被丟（`_seen` 已記錄，不再補下載）；實測後再調 `staleDistanceM`
- 狀態改變時，已發佈的景點不會用新狀態重寫（`exclude_ids`）；只有前方新景點用新狀態
- 固定短句播放完會釋放 audio session，若剛好有主動介紹在播可能提早釋放（極少見）
- `--max-llm-calls` 是新增的硬上限，與「不設每趟用量上限」的偏好不同：預設不啟用真實準備，要明確指定次數才跑；用量仍由 `usage.jsonl` 記錄
- 平台殼層（`JustAudioNarrationPlayer`、`GeolocatorLocationSource`、`build_real_preparer`）沒有單元測試，由模擬器整合測試與 #8 實機覆蓋

踩到的坑：
- `simctl privacy grant location` 要在 App 已安裝後才有效，而 `flutter test` 每次重裝都會重置權限；整合測試期間要用迴圈持續授權，否則系統對話框會蓋住 App
- `just_audio` 只啟用 audio session 不停用：不主動 `setActive(false, notifyOthersOnDeactivation)`，其他 App 會一直被壓低音量（短句播放器原本也有這個問題，已補）
- 選項回呼若用 build 時的狀態，連續快速點選會互相覆蓋（旅人選擇器，測試抓到）

### 下一步：#14 → #13 → #9（不需要實機，2026-10-20）

- 使用者要在 `/clear` 後輸入 `/implement #14`，完成後再 `/implement #13`、`/implement #9`（一次一張）
- **#13、#14 的 issue 內文過時**：寫「播放『額度用完了…』」「播放『我恢復了…』」，但短句 5、8 已取消（設計文件 §9.3、§11、§12）。**以設計文件為準**：額度用完只在畫面提示、不念；恢復或重新連上後自動繼續、不念；連不上主機才播短句 6（App 已有 `FixedPhrase.hostUnreachable`）。我嘗試更新 issue 內文被權限擋下，尚未更新，需要使用者自己改或授權
- 先讀：issue、設計文件 §7、§9.3、§11、§12、§13、本節、`app/lib/tour/tour_controller.dart`、`host/src/buddy_host/tour/session.py`
- #7 留下、這三張會接手的缺口：額度（`quota`）停止後 `TourSession` 不會恢復（#13）；輪詢失敗只 `debugPrint`、沒有「斷線只提示一次、退避重試、連上後不重播」（#14）；`--max-llm-calls` 的 `llm_budget` 停止**不應**自動恢復
- 驗收方式：#14、#13 用 fake 時鐘／模擬事件做單元測試，再用模擬器關掉主機驗一次（做法見 `app/README.md`「模擬器端到端測試」；`simctl privacy grant location` 要在 App 安裝後、且要持續授權）。#9 單元測試不需要 Claude；「GPX 重播驗證好友會引用剛去過的地方」要真實呼叫 Claude，**先跟使用者講次數**
- 不需要實機：#8、#15、#17；#12 要使用者的 Google API key（可能計費）；#10、#11 另議

### 踩到的坑
- **逐句合成會誤判**：兩個字的「哇！」四個 seed 的 CER 都 ≥ 1；管線改成先併段（約 90 字），整段失敗才往下拆（段 → 句 → 分句）
- **SSL**：python.org 版 Python 的 urllib 不認這台機器的憑證，用 `truststore`
- **MPS 的記憶體數字不可信**：`ps` 的 RSS、`/usr/bin/time -l` 都失真，改量系統層（vm_stat + swap）
- **公共 Overpass 常過載**：多鏡像站換站，整個失敗就降級為只用維基座標搜尋
- **真實資料才暴露的排序問題**：行政區標籤、街邊設施（YouBike）、同名重複，已排除
- **個性檔的範本比規則更有力**：範本若示範「哇！」Claude 就會照做；有測試守住
- **驗收的盲點（使用者試聽才發現）**：Whisper 常把句首語助詞與前導聲音當雜音省略，CER 照樣是 0。每個合成單位開頭有一小段 -25～-33 dB 的聲音，接著近乎靜音，約 0.45 秒才開口；Whisper 時間戳記抓不到，改用能量判斷開口點（`speech/onset.py`）
- **「額度」TTS 念不出來**：被念成「眾珠／過煮／夠度」，CER 0.083～0.167 仍過 0.2 門檻，所以短句（≤20 字）門檻收緊到 0.05
- **稿子開頭被整句跳過**：城隍廟前兩句（含廟名）、李臨秋故居第一句連換 4 個 seed 都驗收不過被丟掉。多試 6 個 seed 仍全滅，真正原因：(1) Whisper 把罕用字「隍」寫成同音的「黃」、「它」寫成「他」，短句門檻 0.05 下錯一個字就不過 → CER 把同音寫法視為相同後，城隍廟開場句第 2 個 seed 通過（CER 0）；(2) 「李臨秋」是罕用人名又在冷啟動的句首，真的唸不準（「李丁秋」）→ 個性檔規定第一句不以專有名詞開頭
- **機器記憶體吃緊**：開跑前系統已用 13 GB，swap 近滿，真實執行花了 60 分鐘（RTF 31～58）。**跑語音之前先確認沒有其他大型程式**
- **兩岸用語詞表不能太貪心**：「登錄」是台灣文資正規用語，誤判後已移除；詞表只抓字詞，抓不到語氣或腔調
- Sonnet 寫的稿比規定長（234、267 字；規定 130～200 字），李臨秋故居 50 秒（目標 30～45 秒）
- 模擬器上有 Apple ID 驗證的系統對話框會蓋住 App；改建乾淨的模擬器驗證，驗完刪除
- 全域規則：**所有回覆用繁體中文**（中途有幾輪誤用簡體，已修正）

### 接續指令
```bash
cd host && uv run pytest && uv run ruff check .        # 300 項
cd app && flutter analyze && flutter test              # 26 項
scripts/install-phrases.sh                             # 把 6 句複製進 App（被 git 忽略）
tail -f /private/tmp/claude-503/*/scratchpad/opening.log   # 開場句驗證進度
```

### #14 連不上主機時的處理（`/implement #14`，2026-10-20）

做了（App 端，主機不用改）：
- `HostReachability`（`app/lib/tour/host_reachability.dart`）：記連線狀態與退避（10、20、40、60 秒封頂），只在一次斷線的第一次失敗回報「新斷線」
- `TourController`：輪詢失敗＝斷線，念一次短句 6（`FixedPhrase.hostUnreachable`）；等到沒有介紹在播、沒暫停才念，念的當下不同時開始介紹；連上後安靜繼續、不念、不重播（`_seen`＋游標）；斷線期間不回報位置，連上後補報最新位置；輪詢不重疊
- 輪詢成功後下載失敗：算一次斷線，介紹留在佇列，主機回來後補抓（原本會永久遺失）

驗證：app 119 項、host 372 項、analyze 乾淨。**沒有跑模擬器關主機的端到端**（單元測試用 fake 時鐘涵蓋流程；HTTP 失敗轉成 `TourApiException` 由 `tour_api_test` 涵蓋）。

審查指出但刻意不改：
- HTTP 非 2xx（例如 401 token 錯）也當斷線念短句 6；畫面上的連線 chip 已會顯示「token 不正確」
- 下載一直 404（主機快取被清）也會被當斷線、在退避下重試，直到介紹過期（500 公尺／30 分鐘）才丟
- `_report`、`_restartOnHost` 失敗不計入連線狀態，以輪詢為心跳
- 畫面 chip（`connectionProvider` 自己每 5 秒檢查）與控制器的連線判斷是兩套，短暫不一致可接受
- issue #14 內文仍寫「我恢復了，我們繼續」，以設計文件為準（恢復不念）

### #13 額度用完與用量報告（`/implement #13`，2026-10-20）

issue 內文過時（同 #14）：以設計文件為準，額度用完與恢復都**不念**，只有畫面提示。

做了：
- 主機：`QuotaExceededError.resets_at`（取被拒絕事件的 `resetsAt`，epoch 秒）；`TourSession` 額度停止後，App 下一次回報位置時若已過 `resetsAt` 就以**最新位置**重新準備（不走 250 公尺規則），這次準備就是探測，仍被拒絕就依新的 `resetsAt` 再停；沒有 `resetsAt` 或已過期的值，隔 15 分鐘再試；`llm_budget`／`forbidden_model` 不自動恢復
- 用量報告：`tour/usage_report.py` 從 `usage.jsonl` 篩出本趟呼叫，寫 `~/.buddy-host/out/reports/tour-<開始時間>.json`（每次呼叫的用途、模型、時間、token、5 小時／7 天視窗 utilization、是否撞上限；totals 含各模型次數與用量、utilization 首末差）；`POST /v1/tour/end` 回傳 `summary`；報告失敗只記 log、不讓結束失敗
- App：`TourApi.end` 回傳 `TourSummary?`，結束畫面 `TourSummaryCard`（介紹段數、時間、Claude 呼叫次數、兩個視窗用量與本趟增加、是否撞到上限）；下一趟出發清掉；額度提示在主機恢復後隨輪詢自動消失

驗證：host 397 項、app 127 項、ruff／analyze 乾淨；全程用 fake，**沒有呼叫真實 Claude**。真實事件形狀已用 `~/.buddy-host/usage.jsonl` 的實際紀錄對過（`utilization` 在 `unifiedWindows` 底下、0～1 比例、`resetsAt` 是 epoch 秒）。**沒有驗證**：真的撞到額度時 `status=rejected` 事件的 `resetsAt` 是否在頂層（只有 `allowed` 的真實樣本）；模擬器端到端。

審查指出但刻意不改：
- 恢復時 `stopped_reason` 立刻清掉，若仍被拒絕，App 的提示會閃一下又出現（resetsAt 已知時很少發生）
- 只有 App 回報位置時才檢查恢復（App 不回報就沒有要準備的位置）
- `usage.jsonl` 的 `timestamp` 是呼叫完成時間，跨越出發／結束邊界的呼叫以完成時間為準；結束時還在跑的呼叫會被取消、不入報告
- 「用量變化」不含第一次呼叫本身的消耗
- `--max-llm-calls` 是既有的每行程開發保護，不是每趟上限；是否拿掉由使用者決定
- 問答（暫停問答）尚未實作，這張只涵蓋主動介紹的停止

### #9 旅程記憶（`/implement #9`，2026-10-20）

做了：
- 主機 `tour/journey.py`（`JourneyMemory`）：一趟的範圍（沒按結束、距上次活動不到 2 小時再出發＝接續；否則新的一趟，被丟下的舊趟先寫完用量報告）；這趟去過的地方；跨趟永久記錄講過的景點與稿子（`~/.buddy-host/journey.json`，原子寫入、壞檔改名留存、寫不進去只記 log）；`recent_topics`（這趟最近 5 個地方名）與 `told_before`（每個地方最近 2 次講過的稿子、各截 300 字）有上限
- **「講過」以 App 播完為準**：新增 `POST /v1/tour/played`（不認得的 id 回 200 並忽略）；App 播到最後才回報，送不出去的留著、輪詢連上後補送、最多留 20 筆；被丟掉（走遠／放太久）、結束時被打斷的都不算
- 接上寫稿：`TourSession` 每次準備都帶 `exclude_ids`（含這趟已講過）、`recent_topics`、`told_before`；快取指紋加入 `recent_topics`；`ReplayPreparer` 收下並忽略新參數；`--replay-dir` 不寫 `journey.json`
- `/v1/tour/start` 回應 `resumed`；接續時用量報告涵蓋整趟

驗證：host 422 項、app 133 項、ruff／analyze 乾淨；全程 fake，沒有呼叫真實 Claude。

**還沒做（誠實列出）**
- 驗收「GPX 重播驗證好友會引用剛去過的地方」與「再次經過時稿子明顯換角度」：要真的呼叫 Claude。建議只驗稿子、不合成（合成趕不上步行，見 #7）：用 `build_script_request`＋`ClaudeCliClient`，介紹 A → 帶 `recent_topics=[A]` 寫附近的 B → 帶 `told_before` 再寫一次 A，`max_rewrites=1` 最多 3～6 次 Sonnet。**先跟使用者講次數、取得同意再跑**
- 快取影響（要告訴使用者）：同一條路線重跑不再保證命中舊稿（稿子可能寫「剛剛的 A」）；起點那段仍可命中。每播完一段，之後新準備的稿子都會重寫＝耗額度

審查指出但刻意不改：
- 主機重啟後，App 補送的播完回報會被當未知 id 丟掉（`_published` 只在記憶體；要持久化已發佈稿子才能解，目前不值得）；`end()` 之後才到的回報同理
- 用量報告段數口徑：被丟下的舊趟用「播完數」，`end()` 用「本次發佈數」，接續後會少算；被丟下的舊趟沒有 `stopped_reason`
- `touch` 最多落後 60 秒才存檔；系統時鐘回撥會被當成接續
- 只記「播完的景點」，不記實際走過的位置；「必要時才跳過」（設計文件 §7.6）沒做，一律換角度再講
- `recent_themes`（排序避免重複主題）issue 沒要求，未接
- 巢狀 dict 的 `_visited`、`JourneyMemory` 的可調參數維持簡單，不拆 dataclass／儲存層

### PR #18 review 的兩則建議（2026-10-20）
- App：下載回 404（主機已沒有這段，例如主機重啟）改為丟掉、不重試、不算斷線；`TourApiException` 帶 `statusCode`，連不上、逾時、5xx 仍照斷線處理
- 主機：`finish_tour`（讀整份 `usage.jsonl`）改用 `asyncio.to_thread`，`/v1/tour/start`（替被丟下的舊趟收尾）與 `/v1/tour/end` 都不再卡住事件迴圈
- 驗證：host 424 項、app 137 項、ruff／analyze 乾淨

## #20 問答（主機）：文字問答直通（2026-10-20，分支 `feat/v2-qa`）

做了：
- `POST /v1/qa/ask`（問題＋位置、行進方向、旅人狀態，`more` 表示「再多說一點」）回 id；`GET /v1/qa/answer?id=` 輪詢 `status`（answering／done／failed）、`text`、`searching_web`、`reason`（quota／llm_budget／forbidden_model／error）
- `qa/prompt.py`：個性檔後面接問答專用指示；prompt 帶附近最多 5 個景點（維基摘要截 200 字）、這趟剛講過的、這些景點以前講過的（沿用 #9 上限）；`more` 時帶 `JourneyMemory.last_told()`（只算 App 回報播完的）
- 問答固定 Sonnet、每次新對話；用量記錄沿用 `ClaudeCliClient`（`purpose=qa`）；Fable 由既有 `modelUsage` 檢查擋下
- `ClaudeCliClient`／`BudgetedLlm` 新增 `on_tool`：`content_block_start` 與 `assistant` 兩處的 tool_use 以 id 去重；`WebSearch`／`WebFetch` → `searching_web`
- 抽出 `llm.quota.QuotaGate`：旅程準備與問答共用，任一邊撞到額度兩邊一起停；到恢復時間後下一次呼叫即探測。`TourSession.stopped_reason` 改為 property（額度看閘門）
- `AreaPreparer.nearby()`：與 `prepare` 同一組快取查詢範圍；寫稿與問答共用同一個 `BudgetedLlm`（`--max-llm-calls`）；重播模式問答回 503

驗證：host 498 項、ruff 乾淨；全程 fake LLM／假 `claude` 行程，**沒有呼叫真實 Claude**。

code-review 後修正：
- 競態：旅程被額度閘門擋下後，若問答先在恢復後把閘門打開，旅程要等人走滿 250 公尺才會補準備 → `_run` 被擋下時忘掉錨點（有測試）
- `report()` 的死條件；`_tool_use` 無 id 時的去重 key

審查指出但刻意不改：
- 連續發問不去重、不限併發（每題一次 Claude 呼叫）：#22 會處理 GPU 排程；是否要限制再看實測
- `failed／quota` 不帶恢復時間（App 只要畫面提示，沒要求顯示何時恢復）
- `llm_budget` 不進共用閘門（用盡就是用盡，不會恢復；問答會多走一趟 `BudgetedLlm` 才失敗，無害）
- 例外階梯（Budget → Quota → Forbidden）在 session 與 QaService 各一份、`TourFix` 的匯入方向、`model="sonnet"` 與預設值重複（刻意明確釘住）：判斷題，未重構

**還沒做**：真實 Claude 驗證（問答品質、`searching_web` 真實事件）——要使用者先同意次數。

## #21 問答（主機）：答案語音分段合成與逐段驗收（2026-10-20，分支 `feat/v2-qa`）

做了：
- `qa/segmenter.py`（`AnswerSegmenter`）：串流文字寫完一句就切；第一段盡量短（太短併下一句；第一句超過 40 字在第一個夠長的逗號先切）；之後約 60 字一段
- `QaService`：寫到哪切到哪，一段一段交給 `SpeechPipeline`（驗收、換 seed、拆句、跳過的規則與主動介紹完全相同）；做好的段落出現在 `answer.segments`，`GET /v1/qa/audio?id=&index=` 下載；被跳過的不佔編號；全被跳過回 `failed／no_audio`
- 「收到問題 → 第一段可下載」每題記一筆到 `qa-latency.jsonl`，用量報告新增 `qa`（次數、平均、最大）；App 的結束摘要沒動
- 上網前的開場白不念（指示 Claude 不要先說＋丟掉還沒吐出的文字）
- 介紹與問答共用語音管線，以 `SerializedSpeech`（鎖）輪流使用

驗證：host 540 項、ruff 乾淨；合成器、辨識器、Claude 全是 fake（含一組用真的 `SpeechPipeline` 搭假引擎的測試）。**沒有呼叫真實 Claude／合成。**

code-review 後修正：
- 無標點或超長的第一句：第一段會拖到整個答案寫完 → 在逗號先切（有測試，含逐字串流與一次餵完結果一致）
- 取消與殘留：`_answer` 被取消時合成任務會洩漏、答案失敗或被淘汰後排隊的段落還會合成／補寫檔 → `try/finally` 收掉任務、`_synthesize` 先確認答案仍在進行；`_record_latency` 的例外不再卡住答案
- `SerializedSpeech` 搬到 `speech/serialized.py` 並補測試

審查指出但刻意不改：
- 問答還不會插隊（`SerializedSpeech` 的鎖不保證順序）：#22
- 失敗的答案已做好的段落仍可下載（由 App 決定要不要播）；延遲只記有第一段成功的問答（失敗的不進平均）
- 開場白超過 10 字且在上網前已吐出的話收不回來（prompt 已要求不要先說）
- `qa-latency.jsonl` 不輪替、每次結束旅程整檔讀入（一趟的量很小）
- 每段都被語音管線當成「開場句」多試幾個 seed（段首同樣有專有名詞風險）
- 取消時 `to_thread` 裡已在跑的那一段無法中止，只是不再寫檔
- `reason` 用字串、`question/fix/more` 透傳：判斷題，未重構

**還沒做**：真實合成與端到端延遲量測（M3 上第一段要多久）——要實機／真實 Claude，須使用者先同意次數。

## #22 問答（主機）：問答優先使用 GPU，主動介紹讓路（2026-10-20，分支 `feat/v2-qa`）

做了：
- `SpeechPipeline.run(text, unit_guard=)`：每個合成單位（pipeline 的一個 chunk，含換 seed 重試）前後進出，排程用
- `speech/scheduler.py`（`SpeechScheduler`，取代 #21 的 `SerializedSpeech`）：介紹每個單位開始前，有問答排隊或進行中就等；正在合成的單位做完才讓路；問答全部做完介紹自動繼續。`narration` lane 給 `AreaPreparer`，`answers` lane 給 `QaService`
- **問答整個答案持有一張號碼牌**（`answers.begin()` → `turn.run(段)` … → `turn.end()`）：從開始回答到結束，包含等 Claude 寫下一段的空檔，介紹都不會插進來。`end()` 時還有一段在合成就等它做完才讓出 GPU；等待中被 `end()` 的 `run` 拋 `TurnEnded`；放棄／失敗／取消都會 `end()`
- `QaService` 以 `speech.begin()` 取得 turn，`finally` 一定 `end()`；額度擋下的問題不取號

驗證：host 560 項、ruff 乾淨；全程假合成器（刻意放慢＋Event 卡住）：問答先、介紹後；進行中的單位不被打斷；介紹最終完成；多個問答不同時合成；失敗的問答與介紹單位不卡住別人；Claude 寫字空檔介紹不插隊（含真的 `SpeechScheduler`＋`QaService` 的整合測試）；變異檢查（拿掉讓路條件測試會失敗）。**沒有呼叫真實 Claude／合成。**

code-review 後修正：
- 原本「每段答案各取一次號碼牌」：Claude 寫下一段的空檔介紹會插進來、下一段問答要再等一個介紹單位 → 改成整個答案持有
- `_Narration`／`_Answers` 不再存取 scheduler 私有屬性；補「介紹單位拋例外會釋放 busy」測試；`contextlib` import 移到檔頭

審查指出但刻意不改：
- 兩個介紹同時進來時，單位會交錯（原本的鎖是整段輪流）：實際上主機同一時間只跑一次準備（`TourSession`），不會發生
- 問答被取消後，`to_thread` 裡已在跑的那段仍合成到底才讓出 GPU（無法中止執行緒）
- `pending_answers` 目前只有測試與除錯用
- 獨立的 CLI（`narration`／`speech`／`phrases` 的 `__main__`）自己建 pipeline、不經排程器：手動工具，不在服務行程內

**還沒做**：真實 M3 上「介紹合成到一半時進來的問題要多等多久」的量測——要實機合成。

## #23 問答（App）：按住說話提問、播放答案（2026-10-20，分支 `feat/v2-qa`）

做了：
- `qa/qa_api.dart`（`HttpQaApi`：ask／answer 輪詢／逐段下載）；抽出 `host/host_http.dart`（送出、token、逾時、錯誤統一為 `TourApiException`）與旅程 API 共用
- `qa/speech_recognizer.dart`：引擎可注入；`QuestionListener` 先試本機 zh-TW、被拒絕（`OnDeviceUnavailable`）就改線上並記住；`SpeechToTextRecognizer`（speech_to_text）；Info.plist 加麥克風與語音辨識說明（有測試）
- `qa/qa_controller.dart`：按下開始聽、放開送出；念填空短句 1／2 交替；輪詢答案、出現一段就下載並播一段（各段之間不釋放 audio focus，整個答案播完才恢復）；8 秒沒有任何一段補短句 3、`searching_web` 補短句 4（各一次，已有語音就不補）；額度用完只在畫面提示不念；連不上主機沿用旅程的斷線處理；旅程結束取消
- `TourController`：`beginQuestion／endQuestion`（問答期間不開始新介紹、不念「連不上」）、`noteHostFailed／noteHostReached`、`position`
- `NarrationPlayer`：`releaseFocus`／`release()`；答案用另一個播放器與暫存檔
- UI：旅程中的「按住說話」（`Listener`，按下立刻開麥）、辨識方式、上網中、額度、錯誤提示；`FAKE_QUESTION` 假辨識
- 主機：重播模式（`--replay-dir`）開放問答，回固定假答案與提示音（`qa/replay.py`），供模擬器端到端

驗證：App 207 項、analyze 乾淨；host 566 項、ruff 乾淨。**模擬器端到端通過**（iPhone 16 模擬器：重播主機＋`FAKE_QUESTION`，出發 → 按住 → 放開 → ask → 輪詢 → 下載兩段 → 回到可再問；主機日誌確認）。全程沒有呼叫真實 Claude。

我的解讀（請使用者確認）：
- 「按下去立刻播短句」解讀成**放開（問完）之後**才播：按住時麥克風是開的，這時出聲會被辨識進去。若要按下就播，移動 `_submit` 的 `_say`，並要處理辨識與喇叭聲
- 「再多說一點」由 App 比對辨識出的文字（「再多說」「多說一點」…）決定是否帶 `more: true`

**還沒做**：
- #24：發問時正在播的介紹不會暫停、也不會從中斷的那句接著講（目前只是不再開始新的）
- 實機才驗得到：本機 zh-TW 辨識是否可用（#10）、放開後多久拿到最終文字、麥克風權限對話框、錄音與播放切換的 audio session（plugin 會暫時改成 playAndRecord 並在結束後還原，未實測）

遇到的坑：模擬器第一次建置時 `xcodebuild` 卡在 `ibtoold` 42 分鐘（只用了數秒 CPU）；終止後重跑 75 秒完成。

code-review 後修正（#23）：
- 取消後不釋放 audio focus（答案各段不釋放，只靠結尾的 release）→ `cancel()` 補 `release()`＋停短句
- 短句播完會釋放 focus，造成「短句 → 答案」之間音樂跳回來 → 短句也不釋放，整個答案播完一次恢復
- press → cancel → 立刻再 press 會讓舊的 `session.cancel()` 殺掉新錄音 → 以 `_starting` 串接，舊的收乾淨才開新的（有測試，含 listen／cancel 順序）
- `_audio` 鏈只攔 `Exception`，一個 `Error` 就讓之後的答案都靜音 → 改接住全部
- 短句其實排在 `session.finish()`（最久 3 秒）之後 → 放開當下就念，不等最終文字
- 問答對 HTTP 錯誤的斷線判斷與旅程輪詢不一致 → 對齊：只有 404 不算斷線，其他（含 401、5xx）算
- 驗證：App 212 項、analyze 乾淨；模擬器端到端重跑

審查指出但刻意不改：
- 本機 zh-TW 辨識判斷「不支援」靠套件的英文訊息字串、記住後整個 App 生命週期不重試、先成功過之後本機失敗不會降級線上：實機驗證本機辨識時（#10）再決定
- `SpeechToTextRecognizer` 沒有單元測試（只有實機驗得到）
- `QaController` 直接呼叫 `TourController` 的多個方法、`reason` 是字串、`(generation, id)` 成對傳遞：判斷題，未重構
- `FAKE_QUESTION` 的 override 留在正式 `main.dart`（用 dart-define 控制，預設不啟用）
- 模擬器端到端在修正後重跑通過（全新的 iPhone 16／iOS 18.6 模擬器）。原本那台模擬器跳出「Apple Account Verification」系統對話框（要輸入某個 Apple 帳號的密碼）擋住 App；這是帳號憑證，不由 agent 操作，改建一台沒登入帳號的模擬器繞開

## #24 問答：發問時暫停介紹，答完從中斷的那句接著講（2026-10-20，分支 `feat/v2-qa`）

做了：
- 主機：`speech/units.py`（`unit_starts(wav)`）從 wav 偵測各個合成單位的起點——管線在單位之間插入精確的靜音（全 0 樣本），所以快取命中的舊介紹、重播的介紹都有，不必改快取格式；`TourSession._publish` 把它放進通知事件的 `unit_starts`
- App：`NarrationInfo.unitStarts`（舊主機沒給＝空）；`resume_point.dart` 的 `resumePoint(position, unitStarts)`（落在某句前面 0.3 秒靜音裡視為句界）；`NarrationPlayer.play` 改回傳是否自然播完、可指定起點，並有 `position`
- `TourController`：`beginQuestion`（第一個）停下正在播的介紹、記住接續點；`endQuestion` 後（若使用者沒按暫停）從那一句開頭接著播，接續播完才回報「講過」；再被打斷會重新計算；結束旅程就丟掉；音檔還在下載時開始發問就先放回佇列

驗證：host 574 項、ruff 乾淨；App 231 項、analyze 乾淨（句中被打斷、剛好在句界、沒有介紹在播、暫停中、連續兩次打斷、結束旅程、下載中發問、舊主機沒有起點，都有測試）。全程 fake。

**沒有做 / 不確定**：
- 模擬器端到端沒有涵蓋「打斷介紹」：重播模式需要真實合成過的介紹 wav 才有句子，這邊沒有；實機（#8、#10）才驗得到實際聽感與 `position` 的準確度
- 被打斷時落在句子後面的靜音（上一句剛講完、下一句還沒開始，且超過 0.3 秒前）會重講上一句：主機只附起點、沒附終點；機率低且無害
- `unit_starts` 靠靜音偵測：單位內部若有超過 0.3 秒的「精確 0」靜音會多出一個起點（只會讓接續點更細，不會錯）

code-review 後修正（#24）：
- 競態（審查指出、有測試重現）：① 播放器在寫檔的空檔被 `stop()` 時打斷被吞掉，介紹照樣播完並與發問重疊；② 問題極短（答得很快）時，接續與舊播放的收尾交錯，`_busy` 被清掉、暫存檔被刪、介紹疊播或卡死；③ 已有接續點時再發問會用已停的播放器位置覆寫；④ 剛好在播完的同一刻發問，已回報的介紹末句會再播一次。
  → 播放器 `play()` 一開始就立好狀態；控制器每次播放有自己的 `_Playing`（旗標與完成訊號），接續要等舊的播放收尾完才開始，已播完的不打斷、已有接續點的不覆寫，等待收尾時又發問或暫停就把接續點留著
- 打斷時 `stop(releaseFocus: false)`：不讓其他 App 的音量在打斷與答案之間跳回來
- 句前靜音門檻 0.3 → 0.45 秒（管線預設的單位間隔）：減少在靜音尾段被打斷時重講上一個單位
- 主機 `unit_starts` 只認 16-bit 單聲道
- 驗證：App 234 項、analyze 乾淨；host 575 項、ruff 乾淨

審查指出但刻意不改：
- 起點粒度是「合成單位」（一個 chunk 可含多句）：issue 括號寫「各句（合成單位）」，已在 README 註明
- 單位內部若有超過 0.3 秒的「精確 0」靜音（模型輸出或 int16 截斷）會多出起點：只會讓接續點更細，不會錯；是靜音偵測的啟發式，不是管線記錄
- 主機端 `_publish` 同步讀 wav（120 秒實測約 15ms），未改成 `to_thread`
- `_silenceBeforeSentence` 與主機的 `MIN_GAP_SECONDS` 兩端各寫一份，靠註解同步

## #11 拍照提問（2026-10-20，分支 `feat/v2-qa`）

做了：
- 主機：`qa/photos.py`（`PhotoStore`：JPEG／PNG、8 MB、隨機檔名、權限 0600、保留 24 小時、存取與啟動時清理、不入 repo）；`POST /v1/qa/ask-photo`（base64＋位置＋指南針方向；400／413／503）；prompt 帶照片路徑、`Read` 工具與 `--add-dir`、指南針方向取代走路方向；`QaService.ask_photo` 與一般問答共用額度閘門、GPU 排程、用量記錄
- App：`qa/photo_source.dart`（`image_picker` 相機，縮圖、權限錯誤變成可顯示的訊息）、`qa/compass_source.dart`（`flutter_compass` 的 `headingForCameraMode`）、`HttpQaApi.askPhoto`（上傳逾時 30 秒、讀不到指南針就不帶方向）、`QaController.askWithPhoto`（與按住說話共用「送出 → 跟隨答案」）、「拍照問」按鈕、Info.plist 相機說明；`FAKE_PHOTO` 供模擬器
- 附帶修正：`JustAudioPhrasePlayer` 把短句排成一列、`stop()` 取消排隊中的，修掉剛念完「出發」就發問時的 Loading interrupted

驗證：host 600 項、ruff 乾淨；App 254 項、analyze 乾淨；**模擬器端到端通過**（全新模擬器＋重播主機＋`FAKE_PHOTO`：出發 → 拍照問 → ask-photo → 輪詢 → 下載兩段 → 回到可再問；主機日誌確認）。全程沒有呼叫真實 Claude。

**還沒做（須使用者同意才能做）**：
- 「Claude 能正確讀取照片並回答，回答經過自動驗收」的**真實驗證**：需要真的呼叫 Claude（每次約 50k～80k 輸入 token，Sonnet）。建議 1 次：用一張手機照片、問「這是什麼」，看 Claude 有沒有真的用 `Read` 讀到照片、答案是否合理、合成驗收是否通過。**先請使用者同意次數與哪一張照片**
- 實機：相機權限對話框、指南針準確度、錄音／拍照切換
- 風險（已寫進 host/README）：給了 `Read` 工具，Claude 技術上能讀主機上任何檔案；照片來自使用者自己的手機，屬已知取捨

code-review 後修正（#11）：
- **安全**：照片內容是第三方內容，可能夾帶指示。原本給了裸 `Read`＋`WebSearch`／`WebFetch`，理論上能被誘導讀 `claude-token` 再外送 → 拍照的問題不給上網工具、`Read` 限定在照片資料夾（`Read(//…/photos/**)`，語法經官方文件確認）、prompt 明說照片裡的字不是指示
- **安全（所有呼叫）**：預設內建工具集連 Bash 都有、唯讀指令免詢問 → `ClaudeCliClient` 每次呼叫加 `--tools`，只開這次需要的內建工具，沒有需要就全關（寫稿沒有上網需求的呼叫也因此不再帶一堆用不到的工具）。**尚未用真實 Claude 驗證這個旗標**
- Info.plist 與 README 原本寫「照片只傳給主機」不實 → 改成照實說：主機會請 Claude 看，影像會送到 Anthropic
- `PhotoStore`：資料夾 0700、清理不再因為列不出目錄而拋例外、寫到一半失敗不留殘檔；請求欄位上限對齊 8 MB
- 保留期限：原本只在存照片與啟動時清 → 每次發問清一次＋每小時背景清理
- `JustAudioPhrasePlayer`：載入音檔的空檔被 `stop()` 時不再繼續播
- 驗證：host 612 項、ruff 乾淨；App 254 項、analyze 乾淨

審查指出但刻意不改：
- 只在拍完照之後才讀指南針（使用者可能已轉動手機）：沒有「拍照當下」的鉤子可用，`image_picker` 不提供
- `_say` 與 `JustAudioPhrasePlayer` 各有一層排隊、「這是什麼？」在 App 與主機各寫一份預設：判斷題
- 照片存檔後若 `_start` 之前出錯不會回收：由保留期限兜底
- `--add-dir` 開整個照片資料夾（24 小時內的其他照片都讀得到）

## #8 iPhone 實機背景行為（2026-10-20，分支 `feat/v2-qa`）——**程式面完成，實機驗收未做**

已經有的（#7 就做了）：`UIBackgroundModes` 含 `location` 與 `audio`、Info.plist 的定位說明（有測試）、背景定位設定（`allowBackgroundLocationUpdates`、關掉自動暫停、背景定位指示）、耳機／鎖定畫面的暫停鍵與目前播放資訊（`audio_service`）。

這次做的：
- **請求「永遠」定位權限**：geolocator 在 Info.plist 有 WhenInUse 說明時只會要到「使用 App 期間」，不會升級。`tour/location_permission.dart`：先要「使用 App 期間」、拿到後請求升級成「永遠」（`permission_handler`，Podfile 開 `PERMISSION_LOCATION=1`，iOS 建置通過）；使用者可以只給前者，照樣能出發，升級詢問出錯也不影響已拿到的權限
- 只有「使用 App 期間」時，畫面有紅字提醒鎖定螢幕可能收不到位置（`TourState.locationAccess`）
- `docs/device-verification.md`：**實機驗收清單**（背景 15 分鐘、鎖定畫面、暫停鍵、duck、耗電、本機 zh-TW 辨識、問答延遲、拍照），附結果表格給使用者填

驗證：App 267 項、analyze 乾淨；`flutter build ios --simulator` 通過。

**未做（agent 做不到，必須實機）**：issue #8 的「實機鎖屏 15 分鐘以上位置回報與自動播放持續」「鎖定畫面顯示與暫停鍵有效」「記錄耗電觀察」。請使用者照 `docs/device-verification.md` 驗，把結果貼到 issue。不關 #8。

注意：請求「永遠」的 iOS 行為（升級詢問何時跳出、使用者選擇後的狀態）只有實機看得到。

刻意的決定（#8）：**不強制「永遠」**。issue 與設計文件只說「定位權限要 Always」，沒說拒絕就不能出發；iOS 也不能一次直接要 Always（必須先 whenInUse 再升級）。使用者只給「使用 App 期間」時照樣能出發（出發時 App 在前景、有背景定位指示，iOS 會讓更新持續），但畫面會提醒。**「使用期間」鎖屏是否真的會中斷、要不要改成強制，等實機驗證的結果再決定。**

code-review 後修正（#8）：
- 「永遠」升級詢問加逾時（20 秒）：iOS 沒跳詢問或使用者還在想時不卡住出發，先沿用目前權限
- `requestAlways` 可能在使用者回答之前就先回來（permission_handler 已知的時序問題），而且權限只在出發當下快照 → App 回到前景時重讀（`TourController.refreshLocationAccess`、`HomeScreen` 的 `WidgetsBindingObserver`），使用者到「設定」改成「永遠」後紅字會消失
- Podfile 巨集只加在 `permission_handler_apple`（原本所有 Pod 都加，69 處 → 3 處）
- 實機清單的對話框字樣改成 iOS 實際的「保留使用 App 期間」「改為永遠允許」，並加一項「改成永遠後紅字消失」
- 驗證：App 270 項、analyze 乾淨；`flutter build ios --simulator` 通過

審查指出但刻意不改：`TourState.locationAccess`（預設 always）與 `GeolocatorLocationSource.access`（預設 denied）的預設值不一致、且有「要先呼叫 ensurePermission」的時序耦合——紅字只在旅程進行中顯示，目前不會出錯；之後可讓 `ensurePermission` 直接回傳 `LocationAccess`

## 收尾對照（2026-10-20）

追蹤器上 `ready-for-agent` 的 open issue 剛好是這 8 張（#8、#10、#11、#20～#24），都已處理到 agent 能做的程度。**沒有關任何 issue、沒有 push**。

- #20～#24：完成，合併後可關
- #10（父單）：子單 #20～#24 完成；它的實機項目已拆成 **#25（ready-for-human）**，由使用者在實機上做，所以 #10 要等 #25 才能關
- #11：程式完成；「Claude 真的讀得到照片並答對」要真實呼叫 Claude（須使用者同意次數）
- #8：Always 權限請求與提示完成；鎖屏 15 分鐘、鎖定畫面暫停鍵、耗電要實機

另外：`implement` skill 設定為只能由使用者以 `/implement` 啟動（`disable-model-invocation`），agent 不能呼叫；這次是照它的內容手動執行（TDD → 型別檢查／單一測試檔 → 最後跑全套 → `/code-review` → commit）。

## PR #26 review 之後（2026-10-20）

PR 上的獨立整合審查（https://github.com/wm4n/ai-tour-guide/pull/26）發現並已修：
- **MUST**：旅程自己撞額度後，若問答先探測成功把閘門打開，介紹要等人走滿 250 公尺才會補準備（`_stop` 的 quota 分支漏清 `_anchor`；有測試重現）
- 非 ASCII 的 `X-Buddy-Token` 讓主機回 500（`compare_digest` 對非 ASCII 的 str 丟 TypeError）→ 改比位元組（header 以 latin-1 還原、token 以 UTF-8）；設定檔的 token 含中文也能用
- 問答把主機有回應的 4xx（400／401／413）當成「連不上主機」→ 只有沒回應與 5xx 才算斷線，4xx 只在畫面顯示且不重試
- 答案播放中碰一下按鈕又被系統取消，會停掉整個答案 → 只有「按住中」才因 pointerCancel 取消
- 主機重啟後 `out/answers/` 舊音檔永遠不清 → 啟動時 `clear_stored_audio()`
- 照片 base64 解碼與存檔改在執行緒裡，不卡事件迴圈

第二輪（2026-10-21，使用者要求把還沒處理的建議修完）：
- **取消端點** `POST /v1/qa/cancel?id=`：`QaService.cancel` 先標 `failed／cancelled`、取消任務；`_answer` 收尾拆成兩層 `finally`，收尾時又被取消也一定 `turn.end()`（否則 GPU 號碼牌洩漏、之後所有介紹卡住）。`ClaudeCliClient` 被取消時和逾時一樣殺掉 claude 行程（原本只殺逾時，取消會留下行程繼續耗額度）。App：旅程結束／`cancel()`、逾時、「送出時就已取消、主機回應才到」三條路都通知主機（送不到不報錯）
- 提早失敗時開場短句與被打斷的介紹疊在一起 → `_finish` 先等還在念的短句念完才恢復音量、讓介紹接著播（失敗訊息因此晚約一句短句的時間才出現）
- JSON 契約測試：`contract/` 放主機實際輸出的範例，主機測試比對、App 測試讀同一份

**還沒處理（需要真實呼叫）**：
- `--tools` 對所有呼叫生效、尚未用真實 Claude 驗證（見下方「真實 Claude 驗證」）
- 取消時 `to_thread` 裡已在跑的那一段合成仍會做完才讓出 GPU（無法中止執行緒）

驗證：host 623 項、ruff 乾淨；App 282 項、analyze 乾淨。

## #28 每個聲音可設定語速，回答問題可壓縮長停頓（2026-10-21，分支 `feat/voice-speed`，PR #29）

起因：等 M6 期間試新參考聲音，有的聲音聽起來像在慢慢唸稿（約 4.4 字／秒）。

- 試過被否決的：對成品做時間伸縮（librosa 相位聲碼器）——聲音怪；換語速比較快的參考段落——成品語速不變（4.5→6.1 字／秒的參考，成品都是 4.3～4.4）。
- 採用：在聲碼器之前把 mel 時間軸插值壓短（`install_speed`），1.2 倍試聽沒有怪聲；回答問題再把超過 0.45 秒的停頓縮短（`speech/pauses.py`）。使用者評：壓停頓的像聊天、沒壓的像說故事，所以介紹不壓、問答壓。
- 設定放在各聲音的 `voice.toml`（使用者要求：不是每個聲音都這樣，其他聲音照舊）；`config.toml` 的 `voice` 選聲音；介紹快取記聲音鍵，換聲音用舊稿重新合成、不再呼叫 Claude。
- 端對端（同一份 234 字稿、完整驗收）：介紹 56.0 秒、問答 48.9 秒，與試聽版本（55.6／48.8）一致；原速 66.5 秒。

**踩到的坑**：拿 `out/narrations` 的舊成品（34.7 秒）當 F2 的長度基準，推出「這個聲音慢一倍」「參考錄音的節奏會被學走」兩個錯誤結論；那份成品其實有兩句被跳過、而且是舊版管線。用今天的管線重跑 F2 是 75 秒。比較長度一定要同一條管線、同一份稿子當場重跑。

**還沒做**：使用者親耳驗收正式版（`~/.buddy-host/out/voice-final/`）；選定正式聲音；App 固定短句換聲音後要重做；字音（「廟」→「秒」等聲調錯誤，Whisper 驗收抓不到）。

驗證：host 661 項、ruff 乾淨。

## M6 安裝與固定短句 `--auto`（2026-10-28，分支 `docs/m6-voice-phrases`）

M6（Apple M6、32 GB、macOS 27.0）照 `docs/home-mac-setup.md` 安裝：第 1、3 節完成（`uv sync --group speech` 34 秒、pytest 703 項全過、MPS 可用）；
Tailscale、Claude token、第 6 節啟動前驗證、第 8、9 節使用者決定先跳過。

第 7 節四個聲音在 M6 當地重新產生（不從 M3 複製）；聲音在 repo 一律用中性代號 F2、F3、M1、M2，語速都是 1.2。

| 聲音 | 1 | 2 | 3 | 4 | 6 | 7 | 第一輪 | `--max-seeds 20` 重跑 |
|---|---|---|---|---|---|---|---|---|
| F2 | ✅ | ✅（重跑 seed 4） | ✅ | ✅ | ✅（重跑 seed 5） | ✅ | 339 秒 | 298 秒（2、6） |
| F3 | ✅（重跑 seed 3） | ❌ 20 個都沒過 | ✅（重跑 seed 13） | ✅ | ❌ 20 個都沒過 | ✅ | 379 秒 | 676 秒（1、2、3、6） |
| M1 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 178 秒 | — |
| M2 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | 317 秒 | — |

- 速度：每個 seed 7–10 秒，一個聲音 3–6 分鐘（M3 約 15–50 分鐘）；四個聲音含重跑約 36 分鐘。第一次另外下載模型約 2 分鐘（KittenTTS 約 2 GB、Whisper 約 460 MB）。
- 2 號句「喔，這個有意思，我想想看。」：M3 上兩個聲音 20 個 seed 都沒過；M6 上 M1、M2 第一輪就過，F2 重跑到 20 個有過，F3 仍然沒過。
- 沒過的版本逐筆看轉寫：多半是真的合成失敗——短句被生成成 7–10 秒，Whisper 在多出來的雜音上寫出幻覺字幕或只聽出開頭一個字；F2 的 6 號第一輪把「接著」唸成接近「接住」（M1、M2 同一句都過）。不是指標誤判，所以加 seed 是對的處理。
- 試聽（使用者）：F2 的 2、3 號維持自動採用的版本；M1 的 2 號換 seed 99、3 號換 seed 314（自動採用的 2 號「喔」被聽成「我」）；M2、F3 維持現狀。
- F3 維持「短句未準備」（2、6 號）。

**文件已修**：Tailscale cask 要 sudo、四個聲音與 `voice.toml` 的搬法、模型下載量、M6 實測耗時、重跑指令、2、3 號試聽與換候選的方法。

**工具的小缺口（沒改）**：`--auto` 不記錄沒通過版本的轉寫（要分辨唸錯或誤判得另外重跑）；語氣詞開頭的句子轉寫是空的時候只顯示 `x`，一般句子會顯示 `no words recognised`。

## #33 設定頁：看到主機上的聲音並試聽（2026-10-29，分支 `feat/voice-settings-list`）

- 主機：`voice.toml` 接受 `display_name`、`description`；`GET /v1/voices`（只列有 `voice.toml` 的資料夾、含 `key`、`phrases_ready`、`current`，每次重讀硬碟，壞掉的 `voice.toml` 只略過那一個）；`GET /v1/voices/{name}/phrases/{number}`（只認清單上的聲音與 `PHRASES` 編號，不拿輸入拼路徑）。`current` 這張仍是 `config.toml` 的 `voice`，狀態檔是 #34。
- App：齒輪改開完整設定頁（聲音／家裡的主機）；聲音清單、反灰、目前聲音未準備或不在清單上的警示；離線時顯示最後一次看到的目前聲音（存在 SharedPreferences）。
- 試聽：從主機下載 7 號短句、用自己的播放器（`buddy_preview.wav`）播；沿用 `beginQuestion`／`endQuestion`，`endQuestion` 在 `finally`，下載失敗也一定放開，旅程不會卡住。連按別的聲音：先占住再停前一段，介紹不會在兩段試聽之間被接回去。發問中不能試聽。
- `contract/voices.json`：主機與 App 讀同一份回應。範例顯示名稱用「示範女聲／示範男聲」，真正的名稱只放主機的 `voice.toml`。
- `/code-review` 後修：`VoiceState` 補 `copyWith`；試聽失敗區分「短句沒準備（404）」與「連不上主機」；目前聲音不在清單上要警示。
- 沒照建議改的：設定頁測試留在 `home_screen_test.dart`（從齒輪進去的整合測試、共用同一組 provider）；`beginQuestion` 不改名（語意是「占住介紹」，試聽與發問共用）。

- PR #41 review 後修：試聽播放器丟出非網路錯誤（壞掉的 wav）時顯示「無法播放」，不再成為未處理的例外。

驗證：host 721 項、ruff 乾淨；App 314 項、analyze 乾淨。試聽的音質要等 #37 實機驗收時人耳聽。

## #34 從設定頁切換聲音（2026-10-29，分支 `feat/voice-switch`）

- 主機：`POST /v1/voice`（不存在 404；短句未準備、缺參考錄音或逐字稿 409；切到目前聲音 200 不做事）。立刻回應，合成器在下一個合成單位才換（#38 的 `change_voice`；回答整題用同一個聲音），切換時重讀 `voice.toml`。選擇存在 `voice/current`（原子寫入），`main()` 只解析一次、優先於 `config.toml`，記的聲音不見了就退回。啟動時目前聲音短句未準備會在日誌警告。
- 換聲音時介紹準備器的聲音鍵跟著換。**這一批開始後聲音換了**，剩下的只存稿不合成；合成到一半換了，就丟掉那段音檔（排程器在單位之間換聲音，那段可能混了兩個聲音），不發布也不寫入任何聲音的快取。稿子都留著，之後用新聲音重新合成，不再呼叫 Claude。#31 原本的測試斷言「合成到一半換了仍存在起始聲音底下」，那時聲音不會在執行中換，這次改成新的預期。
- App：點選聲音後，先把 6 句固定短句全部下載進記憶體，再一次存進手機的 `文件/phrases/<聲音鍵>/`（先寫 `.tmp` 再 rename）。接著 `POST /v1/voice`，成功才記住。任何一步失敗（含手機存不下）都不換，並提示原因。切換中，那一列顯示進度，仍可以再點別的聲音（包括點回原本的聲音來取消），以最後一次為準。**換聲音的請求照點選順序送**（用 tail future 串起來）；mutation 測試確認，拿掉串接後「依點選順序」的測試會紅。
- 固定短句優先念手機裡目前聲音的檔案，念的當下才 `ref.read`。不用 watch，否則試聽或切換時會重建播放器，把正在念的短句切掉。手機裡沒有就退回 App 內建的。
- 目前聲音以主機為準：開設定頁、或連線從斷到通（HomeScreen 的 `ref.listen`）時同步，手機裡沒有它的短句就自動下載，不送 POST。
- `/code-review` 後修：抽出 `find_voice`；`select()` 改用 `_currentOf`；存檔失敗要提示；切換中可以點回原本的聲音；prefs 常數改名；測試 helper 去重。
- 沒照建議改的：`voice_api.dart` 兩段雙 catch 維持（和 `tour_api.dart` 一致）；`warn_if_phrases_missing` 回傳 bool 留著給測試；`select()` 的世代計數加 tail future 留著（兩件事各有測試擋：放棄過期的下載、依序送請求）。
- 留給後續票：「這段播完就換，下一段準備中…」的提示，以及已準備好、未播的舊聲音介紹丟掉重做，屬於 #35；`played_ids` 與停住佇列屬於 #36。

- PR #42 review 後修：連上主機補下載短句時，存檔失敗只記錄、不丟出例外；切換成功時，作廢在那之前送出的清單請求，舊的回應不會把剛換好的聲音蓋回去。

驗證：host 742 項、ruff 乾淨；App 342 項、analyze 乾淨。

## #35 旅程中切換：沒播的舊介紹以新聲音重做（2026-10-31，分支 `feat/voice-switch-redo`）

- 主機：每段介紹事件與 narrations 回應帶 `voice`（聲音鍵），`POST /v1/voice` 接受 `playing_id`；端點改成 `async`，在事件迴圈上一次做完（不再用 thread lock），合成器與介紹一起換。`TourSession.change_voice` 撤下已發布、App 還沒回報播完的介紹（`playing_id` 那段除外），**先於下一次準備**呼叫 `preparer.revoice`：把撤下的稿子用新聲音重新合成，不重新排序、不呼叫 Claude。撤下的景點這趟維持排除，重做失敗也一樣。`preparer.voice_key` 改由旅程負責。
- **偏離 issue 原文**：issue 寫「以最後一次位置重新準備」，但快取指紋含「這趟剛講過什麼」，切換前只要剛播完一段，重新準備時指紋就對不上，會重寫稿，違反「不多耗 Claude」。設計文件主機第 3 點已一併更新。
- 準備器：改成每段都用做好當下的聲音合成。#34 的「這一批開始後換了聲音，剩下的只存稿不合成」改成直接用新聲音合成，相關測試改成新的預期。稿子在合成前先存。合成途中換過聲音就丟掉重做，用換聲音的次數判斷（不比聲音鍵，換走又換回也認得出來）。重播模式的準備器也會標聲音鍵。
- App：`NarrationInfo`／`NarrationPoll` 加上 `voice`。旅程 controller 自己記 `_voiceKey` 和換聲音的次數：
  - 換聲音之前送出的輪詢不採用，游標不動。只收目前聲音的介紹。主機的聲音不同就跟上，並補下載短句（`voiceProvider.refresh()`）。
  - 換聲音時，佇列裡別的聲音的介紹丟掉，並移出 `_seen`。正在等音檔的那段，音檔回來時不播。換聲音之後才回來的 404 不記成不存在。
  - 使用者換聲音後，畫面提示「這段播完就換，下一段準備中…」（#34 留下的）。
- contract 新增 `tour-narrations.json`。
- `/code-review` 後修：準備途中換聲音、這次準備又用完次數或撞到額度，重做照樣進行；拿掉重複的快取判斷；切換前就先回 404 的那段，重做版仍進得來；等音檔時換過聲音（含換走又換回）一律不播；跟上主機時不提示。
- 沒照建議改的：`_synthesize` 收一個還沒有音檔的 `PreparedNarration`（`Path()` 佔位）；兩個 controller 互相依賴（換聲音本來就跨兩邊）；聲音鍵仍是字串（沿用既有慣例）；`_synthesize` 的重做迴圈沒有上限（每多一圈都要使用者再換一次聲音）。
- 已知的縫：使用者換聲音時，如果「主機已換、POST 回應還沒到」的空檔剛好有輪詢回來，那次切換不會顯示提示（窗口很窄）。重做要等進行中的那一批準備做完才開始。
- mutation 檢查（拿掉後測試會紅）：
  - 主機：發布時檢查聲音、撤下的景點排除、合成用換聲音次數判斷、快取輪到時才看。
  - App：不採用舊輪詢、等音檔的那段不播、移出 `_seen`、只收目前聲音、404 的換聲音次數判斷。
- 留給後續票：點選就停住佇列、`played_ids`、被打斷的那段不接續（#36）；實機驗收（#37）。

驗證：host 767 項、ruff 乾淨；App 360 項、analyze 乾淨。

## #36 切換不會讓講過的段落再講一次（2026-10-31，分支 `feat/voice-switch-played`）

- 主機：`POST /v1/voice` 接受 `played_ids`，先檢查 404／409，再逐一 `mark_played`（不認得的忽略），最後才撤下未播介紹。**切到目前聲音也照記**（設定頁允許切換中點回原本的聲音，App 收到 200 就清掉待送回報，主機不能漏記）；設計文件主機第 2 點一併更新。README 換聲音段落補上 `playing_id`／`played_ids`，拿掉 #35 已過時的「照樣播出（另案）」。
- App：
  - `TourController.holdForVoiceSwitch`／`releaseVoiceSwitch`（計數，和發問的 hold 同一套寫法）：`select` 一開始就停住，`finally` 放開。停住時不開始新介紹、等音檔回來的那段放回佇列、被打斷的那段不接續；失敗就照常播。計數不跟旅程歸零：切換途中重新出發，新的這趟也等切換完成才開播。
  - `playbackReport`（`PlaybackReport` record）在送出請求當下才取：`playingId` 排除被打斷的那段；`playedIds`＝`_unreportedPlayed`＋被打斷的那段。成功後只清掉這次送出的。
  - 換成了：被打斷的那段不接續、替它收尾（`_busy`、`_playing`，否則新聲音的介紹開不了）。請求送出後才被打斷的（主機不知道）照一般播完回報。聲音沒變（點回原本的）就照常接續。
  - 抽出 `_notePlayed`（播完回報共用，含 20 筆上限）。
- mutation 檢查（拿掉後測試會紅）：等音檔那段放回佇列、被打斷的不放進／不收尾／不丟、清掉已送回報、`playingId` 排除被打斷的、請求後才打斷要另外回報、旅程歸零 hold。`_evaluate` 與 `_resumeInterrupted` 的 hold 檢查各自和後一層是雙重防護（同 `paused`），單獨拿掉不紅、兩層一起拿掉才紅。
- `/code-review` 後修：抽 `_notePlayed`（原本被打斷那段的回報沒有上限）；設計文件第 63 行改成和實作一致；補「空檔播完且回報沒送到」「切換途中重新出發」兩個測試。
- 沒照建議改的：`_dropInterrupted` 沒等前一次播放收尾就清 `_busy`（播放器已在打斷時停掉，下一段還要下載音檔）；`_resumeInterrupted` 清掉 `_interrupted`、等收尾的那一瞬間點新聲音，那段會當成 `playing_id` 送出並用舊聲音接完（主機不重做，不會重講）；主機回的聲音不在清單上（`key == null`）時不清待送回報（之後照常重送，主機冪等）；`_voiceHolds > 0` 散在四處沒收成 getter（各處和 `paused`／`_questionHolds` 的組合不同）。

驗證：host 770 項、ruff 乾淨；App 373 項、analyze 乾淨。

## #15 主機常駐與 TestFlight（2026-12，分支 `feat/host-resident`）

設計 `docs/superpowers/specs/2026-12-10-host-resident-design.md`，計畫 `docs/superpowers/plans/2026-12-12-host-resident.md`。

- 主機：`config.toml` 新增 `max_llm_calls`（正整數，預設 40）；新旗標 `--live`＝真實模式、上限取設定檔，`--max-llm-calls` 仍優先；不帶旗標維持閒置（503）。
- `buddy_host.service`：用 `plistlib` 產生 LaunchAgent plist（`KeepAlive`、`RunAtLoad`、`ThrottleInterval` 10 秒、PATH 以 `claude` 所在目錄開頭、直接用 `host/.venv/bin/python`），另有 `health-url`、`require-tailscale`。
- `scripts/host-service.sh`：`install`（事前檢查 config、loopback、token 長度、用 launchd 的 PATH 跑 `claude --version`；已載入就先 bootout；log 超過 20 MB 輪替；等 `/health` 30 秒）、`uninstall`、`restart`、`status`、`logs`。
- `scripts/setup-home-host.sh`：Tailscale → FileVault → 自動登入 → 電源 → 常駐服務 → 手機；`--check` 唯讀（`scripts/tests/setup-home-host-check.sh` 用假指令確認不會呼叫 sudo／pmset 寫入／launchctl bootstrap 等）。
- `scripts/testflight.sh`：團隊（從 pbxproj 讀、確認付費、有 Apple Distribution 憑證）→ App Store Connect 記錄 → 固定短句 → `flutter build ipa`（建置號預設 yyDDDHHMM，9 位數）→ Transporter → 內部測試；`--check` 唯讀（`scripts/tests/testflight-check.sh`）。
- `docs/home-mac-setup.md` 第 5 節改成步驟腳本與常駐後的操作。
- 和設計不同：plist 由 Python 產生，不放 `host/deploy/` 範本（可單元測試）；`Info.plist` 不加 `ITSAppUsesNonExemptEncryption`（那是代使用者向 Apple 聲明，改由腳本提示在 App Store Connect 回答）。
- 依賴 PR #45：keep-alive 30 秒與簽章團隊 `NFJKB548U7` 只在 #45 上；#45 合併後 rebase，出門前 #45 必須已合併。

M3 上的驗證（2026-12-12；暫存家目錄、label `com.wm4n.buddy-host.test`、`127.0.0.1:18765`、重播模式，不呼叫 Claude）：

- 安裝：`/health` 有回應；plist 通過 `plutil -lint`，`ProgramArguments` 是 `host/.venv/bin/python` 絕對路徑，PATH 以 `/opt/homebrew/bin` 開頭；`env -i` 底下 `claude --version` 通過。
- 重複安裝：先 bootout 舊的再載入，成功。
- 自動重啟：`kill` 主機程序，第 11 秒 launchd 拉起新 pid、`/health` 恢復（`ThrottleInterval` 10 秒）。
- 綁不到位址：先占住 port 再安裝，`install` 等 30 秒後 exit 1 並印出錯誤 log；之後 25 秒內 `runs` 3 → 6、仍保持載入；釋放 port 後第 9 秒恢復。
- 正式安裝（非重播）而 `listen_host` 是 127.0.0.1：exit 1，提示改成 Tailscale 位址，沒有寫入 plist。
- 移除：`launchctl print` 找不到、plist 已刪、port 已關，`~/Library/LaunchAgents` 沒有殘留；真實的 `~/.buddy-host` 沒有被寫入。
- `setup-home-host.sh --check` 在 M3：tailscale／autologin／power／service 未完成、filevault 已完成（這台本來就關著）、phone 需人工；`pmset -g` 前後設定值相同。
- `testflight.sh --check` 在 M3：team 未完成（本分支 pbxproj 仍是 `83H7BFDF44`，Xcode 只認得 `NFJKB548U7`），phrases 已完成。
- host 794 項、ruff 乾淨；兩支 `--check` 假指令測試通過（反向驗證：讓 `check_power` 呼叫 sudo，測試會紅）；`shellcheck scripts/*.sh scripts/tests/*.sh` 無輸出。
- 還沒驗、要在 M6 上做：真實模式（`--live`）在 launchd 底下呼叫 Claude、開機自動登入後自動上線、斷電恢復、iPhone 走 4G＋Tailscale。

## #49 主機日誌（2026-12-25，分支 `feat/host-log`）

- `buddy_host.logs`：`~/.buddy-host/logs/host.log`，每一行（含 traceback、uvicorn 存取紀錄）都有時間、時區與等級；`RotatingFileHandler` 10 MB × 6；寫出前遮掉 App token、`sk-ant-…`、IP 與 `*.ts.net`。
- launchd 的 `host.err.log` 不會自己輪替，所以只有 stderr 是終端機時才同時印到畫面；沒接住的例外、設定檔寫壞、綁不到 port 都改寫進 `host.log`（每 10 秒重啟一次也不會無限長大）。
- 旅程記錄準備的開始／完成／失敗與耗時、發布、播完、停止原因、額度恢復、換聲音、結束；問答只記編號與結果。
- `host-service.sh logs`、`install` 失敗時的提示改看 `host.log`。
- 第三方套件只留警告以上（httpx 的 INFO 會把查詢的座標整串寫出來）。
- 審查後修：遮蔽 `*.ts.net` 的樣式加左邊界（原本 16 KB 的網址會卡住事件迴圈約 30 秒）；日誌檔開不了（例如擁有者是 root）時退回 stderr 並警告，不擋住主機，退回時照樣遮蔽。

## #51 Claude 呼叫上限改成每趟計算（2026-12-25，分支 `feat/trip-budget`）

- 次數從 `BudgetedLlm` 搬到旅程記憶（`journey.json` 的 `llm_calls`，每次呼叫前就寫檔）：新的一趟與按「結束」時歸零，2 小時內接續同一趟與主機重啟都延續。預設仍是 40；舊的 `journey.json` 沒有這個欄位也讀得進來。
- 沒有旅程時的提問：從按「結束」（或從沒出發過）算到下次出發，自成一段、同樣的上限，不佔下一趟；用完了按出發就重新計算。App 只在旅程中能發問，實務上很少走到。
- 上限用完的原因沿用 `stopped_reason: llm_budget`，契約不變。日誌每次呼叫記「Claude 呼叫 n/40」。
- `create_app` 改收 `journey`（原本是路徑），因為呼叫上限與旅程要共用同一份。
- 審查後修：主機剛重啟、App 還沒重新出發就按「結束」時也會收尾旅程記憶（原本下次出發會變成接續、沿用用完的次數），並補寫那一趟的用量報告；`llm_calls` 壞掉（null、非數字、1e400、負數）只把次數歸零，不連累講過的景點；補上真實模式接線的測試（`counter` 接錯會紅）。

## #54 Claude 全部失敗時要重試並告知（2026-12-25，分支 `feat/llm-error`）

- `AreaPreparer.prepare()`：附近有景點但每一段都寫稿失敗時丟 `ScriptsFailedError`，不再回空清單；部分失敗、沒有景點、Claude 回空稿的行為不變。
- `TourSession`：60 秒後以最新位置重試；連續 3 次時 `stopped_reason` 是 `llm_error`（仍在重試，成功就自動消失）。間隔 60、60、120、240 秒，之後每 480 秒：每次重試通常 2 次呼叫、都算進 #51 的每趟 40 次，照固定 60 秒重試的話 20 分鐘就用完，恢復了也沒得用。
- 順手修：重試進行中的位置回報會再排一次準備（人沒動也多做一輪、多花呼叫），改成重試一開始就清掉失敗時間。
- 契約新增 `contract/tour-llm-error.json`。舊版 App 收到不認得的原因會顯示「主機暫時停止準備介紹（llm_error）」，不會壞；App 的文案與契約測試另外補。
- 審查後修：
  - 附近沒有景點或只命中快取時不再當成恢復；真的寫成一段稿（`on_written`）或問答成功（`on_claude_answered`）才清掉 `llm_error`。問答成功時不必等下次重試，馬上補做。
  - 退避上限從 960 秒降到 480 秒：恢復後最多等 8 分鐘，代價是中斷時用得比較快。
  - App 的輪詢也觸發到期的重試（沿用最後一次位置）：站著不動、沒有位置回報時也會重試；額度恢復後的補做一併受惠。
- 已知限制：從頭斷到尾約 2 小時 15 分會用完這一趟的 40 次（斷一小時約 22 次），變成 `llm_budget`。

## #61 合成或存檔失敗時不要一直重試耗掉次數（2026-12-25，分支 `fix/prepare-backoff`）

- 寫稿以外的準備失敗（合成丟例外、磁碟滿、查不到景點）沿用 #54 的退避（60、60、120、240 秒，之後每 480 秒，期間走再遠也不提早試），連續 3 次時 `stopped_reason` 也是 `llm_error`；原因碼共用，App 的文案要寫成中性的「準備介紹一直失敗」。
- 失敗依「查景點／寫稿／合成或存檔」分開記，間隔看總和，各自好了才歸零：合成壞掉時每到新景點 Claude 仍寫得成稿，混在一起記的話永遠退避不了。
- `AreaPreparer`：一段合成或存檔失敗只略過那一段，不取消同一批其他段的 Claude 呼叫；全部做不出聲音丟 `VoicesFailedError`。
- 寫好但沒做成聲音的稿子留在記憶體：磁碟滿、或等重試時別段播完（「剛講過什麼」變了、快取指紋對不上）都不必重寫。旅人狀態、個性檔、那個地方講過的稿子變了，或換了一趟（用出發時間分辨），才重寫。
- 審查後修：同一批只有一段做不出聲音時，做好的照樣發布，失敗的那段照退避自己補做（走 `revoice`，只重新合成；不重新排景點，所以不會拿空出的名額多寫新稿）；換聲音時馬上重試；失敗分開記的三處補上測試。
- 稿子檔、音檔、合成紀錄都先寫暫存檔再一次換上（`buddy_host.files.replacing`）；讀不開的檔案當作沒有：原本壞掉的稿子檔會讓那一帶每次都準備失敗，壞掉的音檔會被當成快取播出去。
- 行為改變：查不到景點之後不再因為走遠就提早重試，一律等退避時間。
- 順手修：主機重啟後按「結束」補寫的用量報告算到按下為止（原本漏掉最後活動之後才完成的 Claude 呼叫）；日誌寫入失敗時，印到 stderr 的訊息也遮蔽、每筆一行。

## #50 App 診斷紀錄（2026-12-25，分支 `feat/app-log`）

- `app/lib/diagnostics/app_log.dart`：JSONL 寫在手機快取目錄的 `log/`（不進 iCloud／電腦備份），一個檔 2 MB、只留前一個，最多 4 MB。寫入排隊、不用等，任何失敗都吞掉；開不了檔就換成什麼都不記的版本，App 照常啟動。
- 記的事件：`location`（含精度）、`poll`、`download`、`narration_ready`、`narration_dropped`（`too_far`／`too_old`／`gone`／`voice_changed`）、`play_start`／`play_end`、`phrase_*`、`question*`、`answer_play_*`、`host_link`、`connection`、`lifecycle`、`tour_*`、`flutter_error`、`uncaught_error`，以及所有 `debugPrint`（`debug`）。不記問題的內容。
- 遮蔽在寫入時做：目前設定的 token、位址、主機名稱照字面換掉，再用樣式清掉網址、IPv4／IPv6、`*.ts.net`；請求路徑留著。
- 設定頁最下面可分享、清除（清除會先問）。新增 `share_plus`（plus_plugins）開系統分享選單。
- 丟棄原因由 `PlaybackPolicy.staleReason` 給，判斷和 `decide` 用同一份規則。

驗證：App 401 項、analyze 乾淨；iOS 模擬器建得起來、啟動後紀錄檔有寫入。分享選單與鎖屏期間的紀錄待實機（`docs/device-verification.md` 第 6 節）。

## #52 來電或耳機斷線後能恢復（2026-12-25，分支 `feat/audio-interruption`）

- 根因：just_audio 自己處理中斷時，iOS 沒給「可以接著播」就永遠不再播；audio session 啟用失敗時它的 `play()` 不返回。我們的播放器又只等「播完」或 `stop()`。
- `AudioInterruptions`（所有播放器共用）接 audio session 的中斷與耳機斷線。`JustAudioNarrationPlayer` 關掉 just_audio 的自動處理，自己來：
  - 中斷：暫停，結束後從 `resumePoint` 算出的句子開頭接著播；回答沒有各句起點，從那一段的開頭。沒收到結束通知就每分鐘試一次（審查後改成不自己試，見最後一節）。
  - 逾時保險：剩餘長度＋5 秒還沒播完就放棄這一段（不算講過）。使用者暫停與中斷期間不計時。載入超過 10 秒也放棄。
  - audio session 啟用失敗：不在中斷中就一分鐘後再試，第三次失敗放棄這一段。
- 耳機斷線：旅程進入 `paused`＋`headphonesLost`，畫面顯示「耳機斷線，已暫停」；回答停在原地、後面各段等「繼續介紹」；試聽直接停掉。iOS 說舊裝置不見時先看目前輸出，還是耳機（例如按住說話時 AirPods 換成通話模式）就不算。
- `releaseAudioFocus` 失敗只記下來，不再讓整段播放變成失敗；沒有在播時 `pause()` 不動 audio session（可能正在錄音）。
- 假播放平台抽到 `app/test/support/fake_just_audio.dart`。

驗證：App 435 項、analyze 乾淨；舊播放器跑新測試有 8 項紅燈（含卡住）；拿掉逾時、重試、暫停停錶、句首接續、回答等待等 7 處，測試都會紅。iOS 實際通知待實機（`docs/device-verification.md` 第 7 節）。

## #53 訊號抖動時不要一直念「連不上」（2026-12-25，分支 `feat/reachability-debounce`）

- `HostReachability` 把兩件事分開：退避從第一次失敗就開始（10 秒起、最長 60 秒，沒變）；`shouldAnnounce` 要第一次到最近一次失敗隔了 60 秒以上、這次斷線還沒念過、離上次念 10 分鐘以上。看最近一次失敗而不是現在時間：退避期間說不定早就連得上，要再試失敗一次才算數。
- 配合退避，實際約斷線後 70 秒念；每次請求都等到逾時的話約 110 秒。
- 第二次斷線如果還在 10 分鐘內就先不念，滿 10 分鐘仍連不上才念。中間成功一次就重新起算。
- `getWithRetry`：GET 連線出錯立刻再試一次，兩次合計不超過原本的逾時；逾時、主機有回應（含 5xx）、POST 都不重送。旅程、問答、聲音與主機狀態檢查共用。
- 發問時連不上，原因只顯示在畫面上，不再馬上念「連不上」（要持續 60 秒以上才念）。
- 設計文件第 12 節與 `app/README.md` 一併更新。

驗證：App 449 項、analyze 乾淨。每 15 秒交替成功與失敗 5 分鐘：念 0 次（原本 10 次，見 #53）。三票疊起來在 iOS 模擬器用重播主機跑過：問答流程通過，兩段介紹都播到最後（34.7、50.7 秒）。實機待 `docs/device-verification.md` 第 8 節。

## #54 App 端：寫稿一直失敗時的提示（2026-12-25，分支 `feat/llm-error-label`）

- 旅程畫面：`llm_error` 顯示「準備介紹一直失敗，主機會自己再試」，主機恢復後自動消失；`llm_budget` 改成說明是這一趟的次數用完、下一趟重新計算（配合 #51）。發問時的 `llm_budget` 文案同樣改成「這一趟」。
- App 端補讀 `contract/tour-llm-error.json` 的測試。
- 一併修 #50：遮蔽 `*.ts.net` 的樣式加左邊界、網址改從 `://` 開始比對，16 KB 的長字串從 2～4 秒降到 0.3 秒內（和 #49 主機端同一個問題）。

## 發問時連不上要立刻念「連不上」（2026-12-25，分支 `feat/llm-error-label`，改 #53）

- 使用者主動問了就要聽得到回應：這題因連不上（沒回應或 5xx）而失敗就念短句 6，每題一次，不受 60 秒與 10 分鐘限制；念過之後背景提示算進 10 分鐘間隔。取代 #53 段落裡「只顯示在畫面上」的作法。
- 送問題、傳照片、等答案失敗都算；主機說答完了、但每一段都因連不上而下載不到也算（原本會安靜結束、畫面也沒有原因）。
- 取消、旅程結束、耳機斷線時不念；額度、次數用完與 4xx 維持只顯示在畫面上。

驗證：App 460 項、analyze 乾淨。

## 獨立審查後補修（2026-12-25，分支 `feat/llm-error-label`，改 #52、#53）

- 等的時候情況變了就不出聲：回答下載完、播放前再確認一次耳機與通話；試聽同樣（原本下載途中斷線會從喇叭播出）。介紹那邊寫檔、載入、啟用 session 的空檔本來就會重查，沒有洞。
- 通話中不自己重試。`audio_session` 0.2.4 只有 `secondaryAudioShouldBeSilencedHint` 與 `isOtherAudioPlaying`，兩者說的都是「別的 App 在播」，Apple 沒有保證包含通話，而且使用者開著音樂時也可能是 true；啟用 session 成功也不代表通話結束（我們可以混音）。所以只在收到結束通知，或使用者按繼續、發問、按出發時恢復。等待時畫面顯示「聲音被來電或其他 App 打斷，等結束後接著講」、按鈕變「繼續介紹」，鎖定畫面也是可以按播放的狀態。
- 不在 App 回前景時自動恢復：通話中打開 App 看畫面很常見，沒有可靠訊號就可能在通話中開口；回前景的人看得到提示，按一下就好。
- 中斷中不開始新介紹，也不念任何短句。
- 載入、啟用 session、跳位置各 10 秒逾時，釋放 session 5 秒；短句載入也有逾時，卡住就換一個原生播放器。
- 旅程念短句（出發、連不上）時不開始介紹，念完、失敗或逾時才重新評估。
- 耳機斷線：先停住，馬上看一次輸出，像斷線的話 0.5 秒後再看一次才算；確認還在就從原地接著播，短句也是。
- 很快地「暫停→繼續」不再釋放正在用的 session。
- 已知限制：兩段介紹之間 session 是停用的，這時來電收不到中斷通知；通話中走到新景點靠 iOS 拒絕啟用來擋。要可靠得用 CallKit 的 `CXCallObserver`（要寫原生程式），實機確認真的會出聲再做。

驗證：App 490 項、analyze 乾淨、iOS 模擬器 build 通過。新測試在實作前有 26 項紅燈；拿掉「斷線前先看輸出」「0.5 秒後再看一次」等 7 處，測試都會紅。

## #55 弱訊號下音檔抓得完（2026-12-25，分支 `fix/audio-download`）

- `HostHttp.download`：不限總時間，20 秒沒收到新資料才放棄（等第一個位元組也算），放棄時中止請求。沒收完或比 `content-length` 短一律算失敗。連線出錯照舊立刻再試一次。
- 控制器每一輪檢查佇列裡缺音檔的：失敗隔 10、20、40 秒，之後每 60 秒再抓；主機斷線期間不抓，恢復時馬上抓。下載失敗不再算「主機斷線」，輪詢才是。
- 抓好了才輪得到它播。原本輪到播放才等音檔、期間不開始別段也不念「連不上」；逾時放寬後，一個很慢的下載會讓整趟安靜。
- 不改送壓縮格式。估算：24 kHz、16 bit 單聲道每秒 48 KB，45 秒 2.16 MB，1 Mbps 要 17 秒、256 kbps 要 68 秒；介紹通常在走到之前幾分鐘就準備好，抓得完。壓成 AAC 48 kbps 約 0.27 MB（八分之一），但主機要多一個編碼步驟（macOS 的 `afconvert` 不需要新依賴，但綁 macOS），而且壓縮格式的開頭延遲會影響句首接續的時間點。看實機 `download` 紀錄的 `ms` 再決定。
- 沒動：回答各段、試聽與短句的下載仍是 10 秒總逾時（檔案小得多）。

驗證：App 505 項、analyze 乾淨；慢速、卡住、斷一半用真的 socket 測過；拿掉長度檢查、中止、間隔、恢復時馬上抓、斷線不抓，測試都會紅。

## #56 GPS 漂移不會丟掉準備好的介紹（2026-12-25，分支 `fix/gps-drift`，疊在 #55 上）

- `PositionFilter`（純邏輯）：誤差超過 100 公尺或為負（iOS 表示座標無效）不採用；兩筆之間換算超過 40 m/s（容許 100 公尺誤差）先當漂移，連續三筆就採用。時間用定位自己的 `timestamp`，系統快取的舊位置也擋得掉。
- 不採用的不更新位置、不回報、不算行進方向，只在診斷紀錄的 `location` 多一欄 `rejected`（`inaccurate`／`jump`）。
- 出發時第一筆太粗：照常出發、念出發短句，等有準的位置才向主機出發（主機上還開著上一趟也一樣）；畫面提示「定位還不夠準」。旅程中連續三筆太粗也會提示，並說明怎麼打開「精確位置」。
- 太粗的定位雖然不採用，但看得出已經離開原地（扣掉誤差還差 300 公尺以上，例如搭上捷運）時，不再講原地的介紹，直到有準的定位。
- 走遠改成一筆一筆數：連續三筆採用的定位都超過 500 公尺才收起來（放掉音檔、不再重抓），走回 350 公尺內放回佇列重抓。事件：`narration_dropped`（`too_far`）、`narration_back`。
- 主機不必改：收起來的介紹在主機上仍是「已發布、沒播過」，這一趟都下載得到；主機重啟過就回 404，照原本的規則讓它重新準備。
- 已知限制：站著不動很久之後的一筆漂移，換算速度不快，仍會採用（要三筆才會收起介紹，收起來也拿得回來）。放超過 30 分鐘的介紹仍會丟掉且這趟不再出現，和距離無關，這次沒動。

驗證：App 532 項、analyze 乾淨；拿掉各條規則的變異測試都會紅。

## #57 App 被系統關掉後能接續旅程（2026-12-25，分支 `feat/resume-trip`，疊在 #56 上）

- 接續只在使用者打開 App（到前景）時發生：接續之後會自己出聲，背景時不動。2 小時從 App 最後還在跑的時候算（旅程中每分鐘記一次）。
- 使用者沒有按出發，所以安靜地接：不念短句，畫面說明「已經接著同一趟」。暫停中被關掉的維持暫停。出發或按繼續時記下是不是用手機喇叭聽；原本戴耳機、重開時只剩喇叭，就停在「耳機斷線，已暫停」。
- 接續不需要連得上主機：沿用 #56 的「先出發、等有位置再告訴主機」。重新出發後，主機用同一個 2 小時規則接續（講過的不重講、呼叫次數不歸零），還沒播的重新發布。
- 提醒是反過來做的：旅程中每分鐘把一則 3 分鐘後的通知往後延，App 不在了系統就會送出；結束時取消，接續時把已經顯示的收掉。App 只是被暫停、沒在跑時也會提醒，這是要的：那時一樣是安靜的。
- 新增 `flutter_local_notifications` 22.3.3（dexterx.dev，Flutter Favorite；23 版要 Flutter 3.44）與它用的 `timezone`。`ios/Runner` 不用改；`Podfile.lock` 有更新。
- 沒送達的「結束」：先記在手機再送，送到一半 App 被關掉也算沒送達。連上主機時補送；下次出發前還沒送達就先送再出發，送不出去就不出發（和原本連不上主機一樣），主機拒絕則照常出發。超過 2 小時的不送。
- 主機沒有改。已知限制：補送時主機把旅程長度算到收到為止，所以 App 不顯示那次的摘要，主機的報告檔最多多算 2 小時；App 斷線一陣子才被關掉時，主機的 2 小時從最後一次位置回報算，可能比 App 先到期，那時主機會算新的一趟（只影響次數重算，不影響使用）。

- 還沒允許通知之前排的，iOS 會直接丟掉；第一次出發要等下一次（每分鐘）往後延才排得上。

驗證：App 567 項、analyze 乾淨、iOS 模擬器 build 通過。模擬器上預先寫入「10 分鐘前還在跑」的旅程、主機連不上，打開 App 會自動接續且沒有念短句；通知在排定的時刻送出，取消後不再送。拿掉各條規則的變異測試都會紅。App 真的被關掉後鎖定畫面看不看得到提醒，待實機（`docs/device-verification.md` 第 11 節）。

### #57 審查後補修（2026-12-25，同一分支另一個 commit）

- 沒戴耳機出發、途中才戴上：每分鐘記「還在跑」時改記成戴耳機。只往這個方向改；從耳機變成喇叭只有使用者自己按出發或繼續才算，免得一次讀錯就從喇叭出聲。
- 下載被拒絕（非 200）時直接掛斷連線；原本沒有人讀那個回應，連線會一直占著。
- 「出發」還在路上時按結束：遲到的出發回應不會清掉「結束」的記號；「結束」也等出發有結果才送，主機才不會先收到結束、再收到出發。
- 播完、主機還不知道的介紹一起存進手機。接續時先補報再向主機出發（出發會讓主機忘掉已發布的介紹），本機也不再播。主機程序在這期間重啟過的話補報會被忽略，仍不會重播，只是主機不會把那個地方記成講過。
- 手機上的存檔逐項容錯：型別不對、時間不合理的當作沒有。
- 刪掉下載回來時「還要不要」的檢查：已經丟掉的那一份沒有人會再用。

驗證：App 583 項、analyze 乾淨；補修的測試實作前有 11 項紅燈。

## #66 在景點附近停留超過 30 分鐘，介紹仍能播（2026-12-25，分支 `fix/long-stop`，疊在 #57 上）

- 30 分鐘的來歷：v1 的佇列規則是「固定時間窗，先訂 10 分鐘」；v2 設計文件只說「內容過時就丟掉」可以當起點；#7 實作時訂成 30 分鐘，沒有寫理由。但稿子拿得到「這趟剛介紹過」與現在幾點，放久了確實會說錯，不能直接拿掉。
- 改成看稿子本身：提到「剛剛」一類的到最早那個剛講過的地方講完 45 分鐘為止，提到時段的到時段結束（至少 30 分鐘），都沒提到的不過期。主機算好、以剩餘秒數給 App（`fresh_seconds`），App 過期就丟、並讓重寫的同一個 id 進得來。
- 過期的在主機撤下；人還在 500 公尺內就只重寫那一段（`only_ids`，不順便挑別的景點），走遠的不重寫。站著不動時，時段照經過的時間往後推。
- 一併修正：「這趟剛介紹過」原本沒有時間限制，吃完飯才寫的新稿也可能說「剛剛的 A」。現在只給講完不到 30 分鐘的。問答的提示有同樣的字眼，這次沒動。
- Claude 呼叫次數：稿子沒提到剛剛或時段的 0 次。提到的，每段過期時多 1 次（用語不合格再多 1 次），而且人要在附近；重寫後通常不會再提到「剛剛」，只有又跨過時段時才可能再一次。附近沒播過的通常是 2 段，都算在這一趟的次數上限裡。另外，講完超過 30 分鐘後 App 重開或主機重啟，沒播的稿子指紋會變，可能要重寫（原本會命中快取）。
- 已知限制：靠字詞判斷，沒列到的說法（例如「前面講過的」）會被當成不過期；只有「幾點」沒有「幾點半／幾點多」的也抓不到。

驗證：host ruff 乾淨、942 項通過；App 590 項、analyze 乾淨；實作前 host 14 項、App 9 項紅燈，拿掉各條規則的變異測試都會紅。沒有真的呼叫 Claude。

### #66 審查後補修（2026-12-25，同一分支另一個 commit）

- 坐著不動時主機拿到舊的當地時間，過期的「這個下午」會再發布並標成新鮮。App 送出發、位置與提問時改用送出當下的時間；主機動手準備時一律把最近一次回報的時間推到現在。
- 重寫併回一般準備流程：同一個排隊、額度與失敗退避，先準備新的一帶，再重寫附近過期的，一次最多 2 段、近的先。只留「指定要哪幾段」這個參數，不然每次重寫會順便挑新景點、多花呼叫。準備失敗改成「忘掉錨點、等退避」，過期不會再蓋掉重試；指定的幾段少一段就算失敗，照退避再試。
- 光是坐到下一個時段、沒有新的回報，不會為同一帶再挑別的景點。
- App：手上那份（佇列或收起來的）收到同一個 id 的新稿就換掉，不管過期了沒；沒過期而音檔相同（主機重啟後重新發布）就沿用。正在播的不動。
- 播完回報附上多久以前播完（`seconds_ago`；換聲音時是 `played_seconds_ago`），契約 `contract/tour-played.json`。雙方都相容舊版：沒給就當剛剛。App 關掉期間的時間也存進旅程存檔。
- 補送上一趟的「結束」時又按了結束：這一趟不再向主機出發。
- 時段字詞加上夕陽、日落、天黑、入夜、宵夜。
- 實測寫稿次數（假 LLM、兩段在附近）：稿子沒提到剛剛或時段，坐 5 小時多 0 次；提到剛剛的多 2 次（每段一次，之後不再）；提到時段的每跨一個時段多 2 次。一直寫稿失敗時照退避重試，到每趟重寫上限為止。

驗證：host ruff 乾淨、964 項；App 603 項、analyze 乾淨；實作前 host、App 各 15 項紅燈。沒有真的呼叫 Claude。

複查後再補（同日，另一個 commit）：重寫失敗時，途中走到的新一帶不再漏掉（錨點一起忘掉）；重寫每趟最多 12 段、失敗的也算（先試過 6 段，Claude 斷十分鐘就用完、恢復後不再重寫，太緊），久坐或一直寫不成都不會耗光次數；手機時鐘往回調時，播完回報的秒數以 0 計，不再被主機拒收而卡住整列。

## #68 語音合成改用 VoiceStudio 的 OmniVoice（2026-12-27，分支 `feat/voicestudio-tts`）

- 使用者聽過四個聲音的新舊對照後同意。設計與實測在 `docs/superpowers/specs/2026-12-25-voicestudio-tts-design.md`。
- 主機自己啟動並看管 VoiceStudio 後端：當掉、卡住、一直回 5xx 就重啟再試一次，再不行才交給既有的失敗退避。
- 聲音鍵加上引擎，新舊引擎的介紹與短句分開放；App 沒有改。KittenTTS 2 留作退路，不自動切換。
- 送進引擎的字轉簡體；合成參數寫死，不受桌面 App 的設定影響。
- 四個聲音的固定短句都用新引擎重做，24 句都有轉寫零錯字的版本；每句 8 個 seed，192 次合成過 171 次。
- PR #70 獨立審查抓到：模型閒置 5 分鐘仍會被卸載（VoiceStudio 有兩個閒置時限，我只設了一個）；另修了孤兒後端沒人關、關機要等重試、後端不能執行時主機起不來。
- 試聽（使用者，2026-12-29）：M1 效果相當好，定為男聲選項，短句沿用自動採用的版本（轉寫漏掉「喔」的 2 號，使用者回報有聽到）。其他三個聲音沒有另外評。
- 還沒驗證：重開機後自動起來（跟著 #15 的常駐服務）、真實模式、iPhone 上的播放。

## #15 TestFlight 準備：Bundle ID 與 Flutter 版本（2026-12-29，分支 `chore/testflight-bundle-id`）

- Bundle ID 改成使用者在 App Store Connect 註冊的 `com.wman.buddytour`（原本是 `com.wm4n.buddyTour`）。對手機來說是另一個 App：舊的要自己刪，主機連線設定要重填。
- 之後在 M6 建置與上傳，它的 Flutter 是 3.50.1，所以 CI 從 3.41.6 升到同一版；最低系統隨之從 iOS 13 變成 iOS 15。別台電腦要建置也得先升到 3.50 以上。
- `flutter/material.dart` 在新版被標成淘汰，8 個檔案先用行內 ignore，改用 `material_ui` 另開 #72。
- PR #73 獨立審查抓到：`image_picker` 引用照片圖庫 API，`Info.plist` 缺用途說明，上傳會被退回；已補並加測試。Swift Package Manager 的關閉改寫在 `pubspec.yaml`，不靠這台的全域設定。
- 驗證：App 605 項、analyze 乾淨、三支腳本測試通過、不簽章的 release 建置成功。
- 1.0.0（263630306）已簽章並上傳，Apple 處理完成（VALID），內部測試群組已建立。簽章沿用這台既有的發佈憑證與 App Store Connect API 金鑰，不需要登入 Xcode。
- 出口合規：使用者決定在 `Info.plist` 聲明 `ITSAppUsesNonExemptEncryption = false`，從下一版生效（取代 #15 當初「不加」的決定）；263630306 這一版沒有帶聲明，仍要手動回答一次。
- 使用者已從 TestFlight 安裝，連得上主機、聽得到 M1（重播模式）。還沒做：行動網路與背景行為的實測、把 `scripts/testflight.sh` 改成這次的簽章與上傳方式。

## #75 罕見地名唸錯、整句被丟掉（2026-12-29，分支 `fix/place-name-speech`）

- 第一次真實 Claude 測試（艋舺龍山寺，1 次）就抓到：引擎唸不出「舺」，講出廟名的那句被整句丟掉，而且重試讓一段要好幾分鐘。
- 合成前把唸不出的地名用字換成同音字；驗收改比讀音；整句漏聽開頭短語（「對了，」）時重聽開頭；大致唸對的收下，不再無聲消失。
- 同一份稿子、同一台、接續跑，合成與驗收秒數：F2 159→47、M1 136→79；F3 57、M2 60（只量新版）。舊版兩個聲音都漏掉講廟名的那句，新版四個聲音都沒有丟句子。量的時候別的專案有測試在跑。
- 模擬走一趟（大稻埕，真實 Claude，累計 6 次／上限 80）：38 秒做好第一段；問答 12 秒、拍照 13 秒有第一段聲音；看圖用和位置無關的招牌確認過。
- 還沒做：請使用者聽過成品。對照表只涵蓋測過的 20 個地名裡唸錯的，遇到新的要再加。
- 句首地名唸錯不再整句消失（#77，PR #78）：句首唸對的優先，都不行才收下最接近的一版；收下門檻 0.25→0.35。真實引擎（M1）測過「茄苳老街」「蚵寮漁港」兩句都保留，但「蚵寮」仍唸不準。

## #83 第一次帶出門的回饋（2026-12-30）

- 使用者：一趟只聽到兩次、稿子制式、剛要進入故事就結束、聲音偏小；模型用 Sonnet 5.6、effort medium。
- 原因（日誌與稿子）：19 段只播 3 段；14 份稿有 12 份照抄提示裡的例句；Claude 拿到的維基摘要中位數只有 91 字；成品約 −25 LUFS；問答第一句重試 10 次，App 等到 120 秒放棄。
- 改法分八個 PR：#80 問答、#89 音量、#90 模型、#91 App 播放、#92 資料、#93 寫法、#94 開車準備、#82 設計文件。
- 驗收（真實 Claude 5 次，累計 33／80）：同一趟連寫 4 個公開地標，383–448 字，四種不同開頭，都停在故事裡，沒有叮嚀、左右或距離。
- 音量：上次出門的 16 份錄音重算，−25 左右變成 −16.1 到 −16.6 LUFS，峰值 −1 dBFS。
- 模擬開車 10 分鐘：平常 3 到 4 段，合成慢近 3 倍時 2 到 3 段。原設計固定往前 600 公尺，模擬後不夠才改。
- 驗收時多抓到一個：「台」「群」被當成簡體字，稿子變長後常湊滿三個字，每次多花一次 Claude 重寫；已修。
- 獨立審查另外抓到：改成一次一段後，同一個地方（地圖上的點和面、或對到同一篇條目）會連講兩次；附近一直沒有故事時，10 分鐘會問 Claude 20 次。都已修並補測試。
- 已知限制：一路都沒有故事時，時速 90 開 30 分鐘仍會用完一趟 40 次；主機重啟後，用快取的介紹沒有記下條目，可能重複；故事裡「清晨四點」這類寫法仍會被當成會過期，走路時可能多重寫一次。
- 還沒做：使用者試聽、新的 TestFlight 版本、真的再走一趟；合成有時慢 3 倍的原因還沒找到。

## #95 第二次帶出門的回饋（2026-12-30）

- 使用者：比之前好很多；但有時講太快、每次都覺得話沒講完就停、問答不好、介面醜，並問能不能接 Hermes。設計在 `docs/superpowers/specs/2026-12-30-second-outing-feedback-design.md`。
- 日期、季節、節慶與行政區（#96，PR #104）：寫稿與問答都知道；提到「今天」或節慶的稿子隔天會重寫。獨立審查抓到「百年老廟」的「年」被當成別的年份，稿子不會過期，已修。
- 結尾（#97，PR #106）：先講出結局再收住，結尾單獨一句問句時由主機刪掉。獨立審查抓到結局和問句寫在同一句時會一起被刪、提示沒有寫「不要編」，已修。真的寫 6 段公開地標：前 4 段由審查者判斷都聽得出講完了，改完提示後再寫 2 段，也都講到結局。
- 主畫面改成石虎同伴（#101，PR #105）：使用者從兩輪六款草圖選的。眼睛看向景點、畫面顯示聽到的問題，iPhone 只用直向。獨立審查抓到 iPhone 的「減少動態效果」沒作用、回答被打斷時畫面沒說明原因、VoiceOver 念不出選了哪個選項；另外把動畫從每次螢幕更新都送一個畫面（120 Hz 的螢幕一秒 120 個）降到一秒最多 12 個。
- Hermes 離線比較（#102）：6 題各跑一次，我的建議是先不換，等問答改完再比；使用者還沒決定。
- 語速（#99，PR #108）：使用者聽過 1.0、1.1、1.2 倍後選 1.0；實測每秒 4.6 字，稿子縮成 280–410 字，維持 60–90 秒。
- 問答（#98）：第一段加長到 25–40 字，段與段之間不再安靜 5 秒；知道他剛聽到哪裡、同一趟最近 3 題，可以追問；是非題會接著多講一件事；最近的景點給 1500 字；問答留在主機 30 天，原文不進日誌。真的問 8 次（舊版 3、新版 5）。
- 問答的獨立審查（PR #109）抓到 Claude 中途出錯時回答原文會進日誌、沒播出聲音的回答會被當成講過，都已修。
- 主機與 TestFlight 1.0.0（263650001）已更新，含 1.0 倍語速與新的問答；還沒在手機上實際問過。
- 真實 Claude 累計 71／120（使用者 2026-12-30 把總上限從 80 提高到 120）。
- 主畫面從石虎改成人物（#111）：使用者實際用過石虎覺得怪，看過三輪草圖與會動的示範後，選 M1 墨鏡、M2 捲髮。換聲音就換人；加了四種街景與三種天色。用假聲音的重播主機在模擬器走過出發、介紹、換聲音、左右對調與發問。獨立審查抓到發問失敗的訊息會被定位提醒擠到看不見、聽人說話時只點一次頭、頭轉過正中間時髮絲亮處會閃，都已修並補測試。
- 兩個女聲的人物（#113）：第一版短髮與丸子頭沒選；使用者要一位時尚、一位青春，第二版選定。
- 2026-12-31：主機已重啟到新版，四個聲音都設好人物（M1 `shades`、M2 `curls`、F2 `chic`、F3 `sweet`），從 `GET /v1/voices` 確認。TestFlight 上傳 1.0.0（263650226）。沒有呼叫 Claude。
- 沒播完的原因（#100）：開始播的介紹全部有播完，少掉的是沒開始播（放太久、離太遠、結束時還在排隊）。
- 還沒做：主機看得到每段有沒有開始播（#100）；使用者在真機上看新主畫面、實際試新的問答。
- 鎖螢幕就沒聲音（#116）：手機診斷紀錄顯示，某次耳機斷線後釋放聲音逾時；在那之前鎖著螢幕播的 25 段全播完，之後 7 段全沒播完，錯誤碼是 iOS 的 `!pla`。推斷是聲音服務重啟、類別掉回預設，而 App 只在開啟時設定一次。改成每次出聲前都重新設定，服務重啟時也馬上設回，固定短句走同一條路，並把類別變掉記進診斷紀錄。獨立審查另外抓到短句收尾會切斷錄音，改成按住說話時先等短句放掉聲音。模擬器不執行這條規則（類別設錯鎖螢幕照樣播完），只能在模擬器確認類別有設回來；真機鎖螢幕還沒驗證。
- 還沒聽的故事（#118）：使用者問能不能把準備好、沒來得及講的列出來之後聽。主機把發布的介紹另存一份在 `shelf/`，聽完、按不聽了或滿 30 天才拿掉；App 在齒輪下面加耳機圖示與清單。沒有旅程時一段接一段播，旅程中只播點的那一段，之後接回原本的介紹；鎖定畫面與耳機鍵在播放期間管的是故事。PM 審查先抓到三件事：主機重寫稿子會刪舊錄音，所以要另存；補聽的不能當成這趟「剛剛講過」；手機沒網路時聽完的回報要留著。模擬器用重播主機走過列出、播放、出發、旅程中點播、暫停、發問後接回。真機鎖著螢幕連續播還沒驗證。獨立審查抓到：下載途中拔耳機，抓好後會自己從喇叭播出來；另外 8 項（上一段的播放位置被當成這一段的、出發要等下一段下載完、舊清單把聽完的放回來等）也一起修並補測試。
- 取消發問後接回的聲音被切斷（#120）：審查 #119 時用真的播放器加假平台重現，原本就有。改成麥克風收好、聲音放掉之後介紹才接著播，下一次開麥克風也等這次收好；麥克風卡住最多等 1 秒。真機上會不會發生沒有確認。
- 2026-12-31：主機已重啟到新版，補進 17 段以前沒聽到的故事（約 14 分鐘；另有 1 段超過 30 天沒放），從 `GET /v1/stories` 與下載錄音確認。TestFlight 上傳 1.0.0（263651814），含鎖螢幕（#116）、還沒聽的故事（#118）、取消發問（#120）。更新本身沒有呼叫 Claude；重啟後手機上沒按結束的旅程自動接上，準備介紹用了 2 次，累計 88／120。
- 還沒做：使用者在真機上鎖著螢幕聽介紹、發問、拔接耳機、從清單連播、用耳機鍵暫停與繼續（#116、#118 的最後一項）。
- 旅程停在暫停時整趟沒聲音（#123）：使用者走了幾趟都沒聽到，未播數量卻一直增加。手機診斷紀錄證實是耳機在口袋裡斷線，旅程自動暫停後 5 小時沒恢復，期間有 3 段走進播放範圍。改成耳機接回來就自己接著講；停著 5 分鐘以上先請主機別準備（不用 Claude），又走了 300 公尺就通知一次。真機還沒驗證，特別是耳機被別的裝置搶走再回來時，讀不讀得到。
- 2027-01-01：#123 已上主機與 TestFlight 1.0.0（270010204）。提醒通知在模擬器上確認有顯示；第一次測試時被系統丟掉，因為那台模擬器設成不允許通知，App 自己的紀錄卻寫著已提醒。當天凌晨 Claude 用到 119 次，看守程式依上限把主機停掉；使用者同意總上限改成 200 次後重開。
- 還沒做：真機確認耳機斷線後接回來會自己接著講（含被別的裝置搶走再回來）、提醒通知有出現、按「繼續」後通知會收掉。
- 前後段銜接（#126）：使用者問前後幾段有沒有連貫。對照紀錄：播完前 30 分鐘內聽過別處的 13 段，只有 2 段提到前面，其中 1 段把早上講的說成「剛剛」。41 份稿子有 30 份在寫的時候什麼都還沒聽過，所以不把銜接寫進故事，改成同一次呼叫另外寫一句、單獨合成，手機開播當下確認那一份稿子真的剛播完才接上。實際寫 5 段：2 段有關的接了、2 段沒接、1 段沒有故事略過，故事本身都沒提到前一段；用真的引擎合成過，接起來的檔案系統讀得懂。獨立審查三輪，抓到標記會被唸出來、前一段換角度重寫後會接到沒聽過的內容、漏寫「剛剛」的稿子不會重寫等，都已修並補測試。真實 Claude 累計 134／200。
- 還沒做：真機上連續聽幾段，確認 #126 接得自然。
- 2027-01-01 使用者三點回饋（#128、#129、#130）：不講地名、團體時不要墓地與限制級、準備好 5、6 段只播 1、2 段。
  - 地名（#128，PR #131）：59 份稿子只有 15 份在開頭講到名字，因為個性檔要求「名字晚一點再帶出來」。改成前兩句就要講，沒講到的由主機補一句。真的寫 4 段：3 段自己講了，1 段由主機補上；那段還有「我現在依這段寫稿」的交代語，也改成不念。
  - 有別人一起聽（#129，PR #131）：看地圖標籤、名稱與條目標題避開，提示也要求別處不講這些；途中有人加入時，正在做的停掉、還沒播的撤下重做。
  - 沒播到（#130，PR #132）：做一段要 1 到 2 分鐘，做好時已經過了。改成過了還沒走遠的也講、間隔縮短、選走路但在搭車時照開車的規則。用真實紀錄重播估算：準備 6／6／9／8 段，以前播 1／2／5／4 段，改後 4／5／9／7 段。
  - 獨立審查抓到：停紅燈時定位飄一下，前面的就被當成過了；認名字會誤判、刪交代語會刪到正常故事；主機還不知道有別人時，App 仍會播一個人做的。都已修並補測試。
  - 中途取消的 Claude 呼叫以前沒記進用量檔：對照日誌少算 5 次，累計至少 159／200。新版會記。
- 還沒做：使用者實際搭車與走路各一趟（#130）。
- 之後再說：下車後站著不動，主機要等下一筆定位才知道改回走路；「北科大」認不得，會多報一次全名；「一九一四年」開頭會被當成講過華山1914；搭捷運出站時方向還是進站前的。
- 選點、這一帶的故事、依車速調整（#133：#134、#135、#136）：使用者問開車的範圍與選點合不合適。看紀錄：44 份稿子有 8 份是連鎖店，用舊規則重選還會選到拆除工程、住宅大樓、汽車旅館；距離只分走路與開車，時速 100 時 500 公尺只有 18 秒。
  - 改成：連鎖店最後才輪到、不講公司史；沒講過的優先；沒有好題材時講這一帶的故事（6 公里內都能播、一區一趟最多 3 段、手上有一段沒聽就不做）；App 算最近兩分鐘的平均時速，45、75 以上各換一套規則。
  - 驗證：真實位置 94 個重放，75 個有資料，沒再選到工地、住宅、旅館，72 個有東西講；模擬時速 25、70、100 各 10 分鐘。真的寫 5 段（4 段這一帶、1 段連鎖店），都有人物與結局。沒有實際坐車驗證。
  - 真實 Claude 累計至少 164／200。
  - 獨立審查抓到：合成壞掉時重試會多花 Claude、開車時仍請小朋友一起找、同一座廟換個 id 就當成沒講過，另外六處小事，都已修並補測試。複審又抓到修正帶進的問題：這一帶的故事一直做不出來時，開車會整路安靜；改成連續失敗兩次就先講別的地方。
- 2027-01-01 23:54：主機已重啟到新版（54c6654），TestFlight 上傳 1.0.0（270012354），含 #126、#128 到 #130、#133。更新本身沒有呼叫 Claude，累計至少 164／200；個性檔改過，舊稿大多會重寫。
- 還沒做：使用者走一趟、坐一趟郊區或高速公路（device-verification 第 14 節）。
- 設定頁重做與 Claude 次數控制（#139：#140、#141、#142，PR #143）：使用者要在 App 裡控制 Claude 次數，並重做和主畫面差很多的設定頁。
  - 次數：主機存每趟與總共兩個上限和累計，每次呼叫前先檢查再記帳，寫稿、問答、命令列工具都經過同一處。以前總上限靠一支看守程式停主機，改成只停 Claude，講過的與已經準備好的照樣能聽。App 調高後接著準備，不用重新出發；用完時主畫面會寫，鎖著螢幕有通知。
  - 設定頁：深色底、黃色與膠囊按鈕，用人物卡片選聲音，進階的東西收在最下面。
  - 驗證：模擬器配重播主機走過用完、通知、調高後恢復，字放大時不破版。模擬器多抓到 − ＋ 會隨說明文字長短跳動，連按會按歪，已修並補測試。沒有呼叫 Claude。
  - 獨立審查抓到：第一段還在合成時調高上限會沒有效果，做完後反而卡在「用完了」；另外還是不夠時通知會重複發、換主機時一直「讀取中」、沒設定主機時也是、舊旅程會讓設定頁誤說用完。都已修並補測試。
- 2027-01-02 00:49：主機已重啟到新版（a123ad1），從 `GET /v1/claude` 確認每趟 40、累計 166／200，看守程式不再需要。TestFlight 上傳 1.0.0（270020049），含 #139。更新本身沒有呼叫 Claude。
- 還沒做：使用者在真機上看新的設定頁、調一次次數（device-verification 第 15 節）。
- 開場、收尾、找吃的、問眼前的東西（#145：#146–#151、#12，PR #152、#153、#154）：使用者聽完兩趟後的四點回饋。
  - 收尾與開場：故事最後收住、停一下才結束；開頭先說聊哪裡、大概在哪（分「就在附近」與「離開後才聽」兩種，用走路時間講）。同一帶只交代一次，剛聽完相關的就直接接。另外合成，不寫進故事。
  - 找吃的：主機先到 Google 地圖分類查（老店小吃、熱門、特色，加上適合同行的人），Claude 只從名單裡挑三家講，最後反問，安靜 12 秒等他回。免費金鑰一天最多 50 次，用完就照舊由 Claude 上網。App 有店家卡片，點了開 Google 地圖。
  - 問眼前的東西：問「這棟、這條河、那座山」時查開放街圖身邊有什麼，對不上就說沒把握、請他拍照。公開地標實測 0.3 到 1.2 秒。
  - 驗證：79 份現有的稿子一字不變；模擬器用假資料走過推薦、等 12 秒、接著播、卡片、開地圖、遠近開場與銜接。模擬器抓到提醒出現時店家列會移動，點到下一家。
  - 獨立審查抓到：回答「第二家」會重新查、把名單蓋掉；「車站附近」「走路五分鐘」被當成外地（改成先認行政區名稱，其他的看查到的店有沒有聚在一起）；走遠了問「附近還有什麼」拿到舊名單；上網推薦後「第二家」對到舊名單；聽完故事半小時內「那座橋」都不查；故事略短時答案會被唸出來。都已修並補測試。
  - 沒有做：預告下一段（下一段不一定播得到）；平常不主動講「網路名店」（Google 沒有這一類，他指名才上網查）。
- 真的試聽（2027-01-03，PR #155）：使用者同意最多 15 次 Claude、20 次 Google。公開地標寫了幾段故事、問了找吃的、接著問、問眼前的河與建築。
  - 好的：開場、銜接、留懸念的收尾都照設計；推薦分三類、說必吃、走多久、幾點收；問河會說正前方是新店溪。
  - 試出並修好：店名帶「 - Google Maps」；介紹被切掉；沒看有沒有開；同名的公館混進苗栗；店名中英文連寫認不出，「第二家」對到別家；公車路線與監視器把西門紅樓擠出清單；收尾的小事和故事無關、每段都用「對了」；Claude 漏寫標記時，兩句開場會在故事最後被唸出來。
  - 獨立審查抓到：問晚餐或明天早餐時，把到時才開的店標成沒開；附近一家分店就把他問的外地全部丟掉；沒開的店占掉名額。都已修並補測試。
- 還沒做：使用者實際走一趟（device-verification 第 16 節）。

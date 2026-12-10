# 主機常駐與 TestFlight（#15）設計

上層 issue：#15（屬於 #1）。短版設計：只動主機的一個設定值，其餘是腳本與文件。

## 為什麼

使用者出門旅行時，家裡的 M6 Mac 要一直撐著：不睡眠、斷電恢復後自己開機上線、Buddy Host 開機自動啟動且掛掉自動重啟。這是台北實地走一趟（#17）的前提。App 要有一版 TestFlight 內部測試版，出門時不必靠 Xcode 安裝。

現況：M6 已經照 `docs/home-mac-setup.md` 裝好 repo、Claude token、聲音、Tailscale（PR #40），目前手動在終端機啟動主機。主機只綁 Tailscale 位址（`config.py` 只接受 100.64.0.0/10、fd7a:115c:a1e0::/48 與 loopback）已完成。

## 目標

1. Buddy Host 以 launchd **LaunchAgent**（使用者登入後執行）常駐：開機登入後自動啟動、結束就重啟。
2. 斷電恢復後不需要人：**關 FileVault＋自動登入**＋`pmset autorestart 1`【使用者決定：選 A】。
3. Claude 呼叫上限改由 `config.toml` 的 `max_llm_calls` 提供，預設 **40**【使用者決定：選 A，預設值採提案】；plist 不寫死次數，改數字只要改設定檔再重啟服務。
4. 兩支互動式步驟腳本：
   - **家裡主機**（在 M6 上跑）：Tailscale、關 FileVault、自動登入、電源設定、安裝服務、驗證。每一步先檢查做過沒有，做過就跳過（M6 已完成大半）。
   - **TestFlight**（在開發筆電上跑）：簽章團隊、App Store Connect 的 App 記錄、建置、上傳、內部測試員。
5. 在 M3（公司筆電）上先驗證服務腳本，不呼叫 Claude，驗完移除乾淨。

## 非目標

- 每天的呼叫上限（從 `usage.jsonl` 計算，重啟不歸零）：之後真的被吃太多再做（方案 C）。
- 主機卡住但沒結束時的看門狗：launchd 只處理「程序結束」。
- 開 FileVault 下的無人值守開機。

## 反目標（做了也算失敗）

- 直接執行 `python -m buddy_host`（不帶旗標）就進入真實模式、開始耗額度。不帶旗標仍維持現在的行為（旅程端點 503）。
- 任何 Tailscale 位址、token、Apple ID、團隊憑證寫進 repo（repo 是公開的）。plist 由腳本在本機產生，不入 repo；repo 只放範本。
- 步驟腳本代替使用者輸入密碼、登入帳號，或以 `-y` 之類的方式跳過確認。

## 限制

- launchd 的 PATH 只有系統預設：`uv`、`claude` 要用絕對路徑。安裝時偵測，寫進產生的 plist（`claude` 由主機以子程序呼叫，PATH 要包含它所在的目錄）。
- 開機時 Tailscale 可能還沒拿到位址，主機綁不到就結束：靠 `KeepAlive`＋`ThrottleInterval`（幾秒）重試，不另外寫等待邏輯。
- 要用 GPU（KittenTTS／Whisper）與 Tailscale App 的登入工作階段，所以是 LaunchAgent，不是 LaunchDaemon。
- 公司 M3 不能裝 Tailscale，從這台連不到 M6；M6 的部分由使用者回家後照步驟腳本執行。
- 會耗 Claude 額度的動作（真實模式的首次驗證）照 `docs/home-mac-setup.md` 第 8 節，先決定次數再做。

## 考慮過的做法

| 做法 | 取捨 | 結論 |
|---|---|---|
| 1. repo 提供 plist 範本＋服務腳本＋兩支步驟腳本 | 用 macOS 內建的 launchd，不多裝東西；腳本可在 M3 先驗 | **採用** |
| 2. 交給 `brew services`／supervisord／pm2 | 要多裝一套東西或包成 formula，launchd 已足夠 | 不採用 |
| 3. 只更新 `docs/home-mac-setup.md`，全部手動 | 違反票上「互動式步驟腳本」，手寫 plist（PATH、絕對路徑）最容易錯 | 不採用 |

## 設計

### 主機程式

- `config.toml` 新增 `max_llm_calls`（正整數，預設 40；0、負數或非整數報 `ConfigError`）。
- 新增一個明確的旗標（名稱由 builder 定，例如 `--live`）：真實模式，上限取 `config.max_llm_calls`。`--max-llm-calls N` 維持原樣、優先於設定檔；`--replay-dir` 與兩者互斥。
- 不帶任何旗標：行為不變。

### 服務腳本（`scripts/host-service.sh`）

- 子命令：`install`、`uninstall`、`restart`、`status`、`logs`。
- `install`：偵測 repo 路徑、`uv`、`claude` 的絕對路徑，由 `host/deploy/` 的範本產生 `~/Library/LaunchAgents/<label>.plist`，`plutil -lint` 通過才 `launchctl bootstrap gui/$UID`。`KeepAlive` 為真、`RunAtLoad` 為真、`ThrottleInterval` 數秒、`WorkingDirectory` 為 `host/`，stdout／stderr 寫到 `~/.buddy-host/logs/`。
- 安裝前檢查：`~/.buddy-host/config.toml` 存在且 `listen_host` 不是 loopback（正式安裝），`claude-token` 非空（只檢查長度，不印內容）。
- `uninstall`：`launchctl bootout`、刪 plist；log 留著。
- 為了在 M3 上驗證，腳本要能指定 label、主機家目錄（`BUDDY_HOST_HOME`）與重播模式，正式安裝用預設值。

### 家裡主機的步驟腳本（`scripts/setup-home-host.sh`）

每一步先檢查，做過就顯示「已完成」跳過；只能人做的步驟講清楚在哪裡點、等使用者按 Enter 後再驗證：

1. Tailscale App 已安裝、已登入、取得 `100.x` 位址，且與 `config.toml` 的 `listen_host` 一致；Tailscale 設為登入時啟動。
2. 關 FileVault（`fdesetup status` 檢查；關閉要使用者在系統設定操作，解密在背景跑一段時間）。
3. 自動登入（系統設定 → 使用者與群組）；並建議設定「螢幕關閉後立即要求密碼」，讓自動登入後的桌面在螢幕關閉時鎖上（LaunchAgent 不受鎖定影響）。
4. 電源：`sudo pmset -a autorestart 1`、接電源時不睡眠（`sleep 0`、`disksleep 0`），螢幕可以關；`womp 1`。sudo 密碼由使用者自己輸入。
5. `host-service.sh install`，等 `/health` 回應。
6. 提示使用者拿 iPhone，關 Wi‑Fi 走 4G＋Tailscale，用 Safari 開 `http://100.x:8765/health`；最後建議重開機一次，確認回來後服務自動恢復。

### TestFlight 的步驟腳本（`scripts/testflight.sh`）

在開發筆電上跑：

1. 簽章團隊是 `NFJKB548U7`（使用者個人付費帳號）；沒有有效憑證時，提示在 Xcode 登入帳號，由自動簽章產生。
2. App Store Connect 有 `com.wm4n.buddyTour` 的 App 記錄（沒有就帶使用者建立）。
3. `app/assets/phrases/` 存在（缺了先跑 `scripts/install-phrases.sh`）；建置號要比上一次上傳的大。
4. `flutter build ipa --release`。
5. 用 Transporter 上傳產生的 `.ipa`（使用者自己登入，不在腳本裡處理 Apple ID 或 App Store Connect API key）。
6. 在 App Store Connect 把自己加成內部測試員；手機裝 TestFlight 安裝。

### 文件

- `docs/home-mac-setup.md` 第 5 節（防止睡著）改成指向步驟腳本，並說明常駐後怎麼看 log、怎麼改上限、要手動跑重播模式時先停服務（同一個 port）。PR #40 也改這份文件，先等 #40 合併再改，避免衝突。
- `host/README.md` 補 `max_llm_calls` 與新旗標。

## M3 上的驗證（不呼叫 Claude）

用測試用的 label、暫存的 `BUDDY_HOST_HOME`（`127.0.0.1`、另一個 port）、重播模式：

- 產生的 plist 通過 `plutil -lint`，裡面是絕對路徑。
- 安裝後 `/health` 有回應；`kill` 掉程序，幾秒內 launchd 拉起新的 PID。
- 綁不到位址（例如 port 被占用）時會反覆重試，不會讓 launchd 放棄；釋放後恢復。
- `uninstall` 後 `launchctl print` 找不到、plist 已刪。
- 兩支步驟腳本通過 `shellcheck`；家裡主機那支在 M3 上跑，到需要 sudo 或系統設定的步驟前能正確判斷「已完成／未完成」。
- 主機：`max_llm_calls` 解析與新旗標有單元測試，host 測試全過、ruff 乾淨。

## 留給 builder

- 新旗標的名稱、label 名稱（例如 `com.wm4n.buddy-host`）、`ThrottleInterval` 的秒數。
- log 要不要在 `restart` 時依大小輪替（輪詢每 5 秒一筆存取記錄，一週約十幾 MB）。
- `Info.plist` 是否加 `ITSAppUsesNonExemptEncryption`，省掉每次上傳的出口合規詢問。

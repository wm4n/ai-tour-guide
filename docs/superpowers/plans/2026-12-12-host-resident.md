# 主機常駐與 TestFlight（#15）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Buddy Host 以 launchd LaunchAgent 常駐、上限改由設定檔提供，並提供家裡主機與 TestFlight 兩支互動式步驟腳本。

**Architecture:** 主機多一個設定值 `max_llm_calls` 與一個 `--live` 旗標。plist 由新模組 `buddy_host.service` 用 `plistlib` 產生（可單元測試），`scripts/host-service.sh` 只負責偵測路徑、事前檢查與呼叫 `launchctl`。兩支步驟腳本各自把每一步拆成唯讀的 `check_*` 與會動手的 `do_*`，`--check` 只呼叫前者。

**和設計文件的差異：** 設計寫「`host/deploy/` 的範本」；本計畫改由 `buddy_host.service` 用 `plistlib` 產生 plist（可單元測試、不必在 shell 裡處理 XML 跳脫），repo 一樣只放產生器、不放任何本機路徑。`Info.plist` 不加 `ITSAppUsesNonExemptEncryption`（設計留給 builder）：那是代使用者向 Apple 聲明，改由 TestFlight 腳本提示使用者在 App Store Connect 回答。兩項都在 Task 7 的 `tasks/todo.md` 記錄。

**Tech Stack:** Python 3.12（pytest、ruff、plistlib）、bash（shellcheck）、launchd、`pmset`／`fdesetup`、Flutter `build ipa`、Transporter。

**Spec:** `docs/superpowers/specs/2026-12-10-host-resident-design.md`

## Global Constraints

- 分支 `feat/host-resident`（從 main 切出）；PR #45 合併後 rebase。不改 `uvicorn.run(...)` 那幾行與 `host/tests/test_main.py`（#45 會動到）。
- repo 是公開的：不得寫入 Tailscale 位址、token、Apple ID、憑證；plist 只在本機產生，不入 repo。
- `max_llm_calls` 預設 **40**；`ThrottleInterval` **10** 秒；label 預設 `com.wm4n.buddy-host`。
- 不帶旗標執行 `python -m buddy_host` 的行為不變（旅程端點 503）。
- 啟動指令用 `host/.venv/bin/python -m buddy_host`，不用 `uv run`。
- 步驟腳本不代替使用者輸入密碼或登入；`sudo` 一律由使用者在提示後自己輸入；不使用 `-y` 類跳過確認。
- `--check` 不得呼叫 `sudo`、`fdesetup disable`、`pmset` 的寫入、`sysadminctl`、`launchctl bootstrap`／`bootout`／`kickstart`，也不讀標準輸入。
- 在 M3（公司電腦）上：服務只用暫存家目錄＋測試 label＋重播模式；家裡主機腳本只跑 `--check`。不做任何真實 Claude 呼叫。
- bash 腳本開頭 `set -euo pipefail`，風格照 `scripts/play-gpx.sh`（中文訊息、`-h` 印檔頭說明）；通過 `shellcheck`。
- 檔案刪除／移動在腳本裡用 `/bin/rm`、`/bin/mv`（使用者的 shell 有互動別名）。

## Review Focus

1. **開機時 Tailscale 還沒拿到位址**：主機綁不到就結束，launchd 每 10 秒重試、不放棄；位址出現後自動恢復。→ Task 8 用「port 被占用」模擬，確認會一直重試、釋放後恢復。
2. **launchd 底下找不到 `claude`**：plist 的 PATH 要含 `claude` 所在目錄；`claude` 若是 symlink，PATH 用 symlink 所在目錄即可。→ Task 4 的事前檢查用 `env -i` 跑 `claude --version`；Task 3 測 PATH 第一段是 `claude` 所在目錄。
3. **已安裝時再 `install`**（例如改了設定想重裝）：要先 bootout 舊的再 bootstrap，不能報「已存在」失敗。→ Task 8 連續 install 兩次。
4. **正式安裝卻還綁 loopback**（`config.toml` 沒改 `listen_host`）：手機永遠連不到，安裝要直接擋下並說明。→ Task 3 測 `require-tailscale` 對 127.0.0.1 失敗；Task 8 驗 `install`（非重播）在 loopback 設定下失敗且未寫入 plist。
5. **`--check` 意外動到系統設定**（M3 是公司電腦）。→ Task 5 的 shim 測試：`--check` 期間任何被禁止的指令被呼叫就失敗。

---

### Task 1: `config.toml` 的 `max_llm_calls`

**Files:**
- Modify: `host/src/buddy_host/config.py`（`HostConfig`、`load_config`）
- Test: `host/tests/test_config.py`

**Interfaces:**
- Produces: `HostConfig.max_llm_calls: int`（預設 `DEFAULT_MAX_LLM_CALLS = 40`）

- [ ] **Step 1: 寫失敗的測試**

```python
def test_max_llm_calls_defaults_to_40(tmp_path: Path):
    assert load_config(tmp_path).max_llm_calls == 40

def test_max_llm_calls_from_file(tmp_path: Path):
    write_config(tmp_path, "max_llm_calls = 12\n")
    assert load_config(tmp_path).max_llm_calls == 12

@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"40"', "true"])
def test_max_llm_calls_must_be_positive_int(tmp_path: Path, value: str):
    write_config(tmp_path, f"max_llm_calls = {value}\n")
    with pytest.raises(ConfigError, match="max_llm_calls"):
        load_config(tmp_path)
```

- [ ] **Step 2: 跑測試確認失敗**：`cd host && uv run pytest tests/test_config.py -q` → 新增的 3 個（7 案例）失敗。
- [ ] **Step 3: 實作**：`HostConfig` 加 `max_llm_calls: int = DEFAULT_MAX_LLM_CALLS`；`load_config` 驗證「是 `int` 但不是 `bool`，且 > 0」，否則 `ConfigError("max_llm_calls 要是正整數…")`。
- [ ] **Step 4: 跑測試確認通過**：同上指令全綠。
- [ ] **Step 5: Commit**：`feat(host): config.toml 可設定 Claude 呼叫上限 max_llm_calls（預設 40）(#15)`

### Task 2: `--live` 旗標

**Files:**
- Modify: `host/src/buddy_host/__main__.py`（`main()` 的 argparse 與模式判斷；不動 `uvicorn.run` 區塊）
- Create: `host/tests/test_cli_mode.py`（不用 `test_main.py`，避開 #45）
- Modify: `host/README.md`（用法區塊第 12 行附近、第 111 行「Claude 用量保護」）

**Interfaces:**
- Consumes: `HostConfig.max_llm_calls`（Task 1）
- Produces: `real_mode_cap(*, live: bool, max_llm_calls: int | None, config_cap: int) -> int | None`（`buddy_host.__main__`）；CLI `--live`

- [ ] **Step 1: 寫失敗的測試**

```python
from buddy_host.__main__ import real_mode_cap

def test_no_flags_stays_idle():
    assert real_mode_cap(live=False, max_llm_calls=None, config_cap=40) is None

def test_live_uses_config_cap():
    assert real_mode_cap(live=True, max_llm_calls=None, config_cap=40) == 40

def test_explicit_cap_wins_over_config():
    assert real_mode_cap(live=True, max_llm_calls=5, config_cap=40) == 5
    assert real_mode_cap(live=False, max_llm_calls=5, config_cap=40) == 5
```

另加一個 argparse 層級的測試：`--replay-dir X --live` 會 `SystemExit`（把 parser 抽成 `build_parser() -> argparse.ArgumentParser`，測試呼叫 `parse_args` 後走 `main` 相同的互斥檢查函式 `check_exclusive(args)`）。

- [ ] **Step 2: 跑測試確認失敗**：`uv run pytest tests/test_cli_mode.py -q` → ImportError。
- [ ] **Step 3: 實作**：`build_parser()` 加 `--live`（說明：「真實準備與問答，上限取 config.toml 的 max_llm_calls」）；`check_exclusive(args)` 在 `--replay-dir` 與 `--live`／`--max-llm-calls` 同時出現時 `sys.exit("--replay-dir 與 --live／--max-llm-calls 擇一")`；`main()` 用 `real_mode_cap(...)` 的結果取代原本的 `args.max_llm_calls is not None` 判斷，傳給 `build_real_services`。
- [ ] **Step 4: 跑全部主機測試**：`uv run pytest -q && uv run ruff check . && uv run ruff format --check .` 全過。
- [ ] **Step 5: README**：用法區塊加 `uv run python -m buddy_host --live   # 真實模式，上限取 config.toml 的 max_llm_calls（預設 40）`；「Claude 用量保護」補一句上限也可寫在 `config.toml`，`--max-llm-calls` 優先。
- [ ] **Step 6: Commit**：`feat(host): --live 以設定檔的上限啟動真實模式 (#15)`

### Task 3: `buddy_host.service`——產生 plist 與讀設定

**Files:**
- Create: `host/src/buddy_host/service.py`
- Test: `host/tests/test_service.py`

**Interfaces:**
- Consumes: `load_config()`、`HostConfig`（Task 1）
- Produces（`scripts/host-service.sh` 依賴這些子命令與輸出格式）：
  - `DEFAULT_LABEL = "com.wm4n.buddy-host"`、`THROTTLE_SECONDS = 10`
  - `launch_agent(*, label: str, python: Path, host_dir: Path, claude: Path, buddy_home: Path | None, log_dir: Path, mode_args: list[str]) -> dict`
  - `health_url(config: HostConfig) -> str`（IPv6 加中括號）
  - `is_loopback(config: HostConfig) -> bool`
  - CLI `python -m buddy_host.service plist --label L --python P --host-dir D --claude C --log-dir G [--buddy-home H] -- <mode args…>`：plist XML 印到 stdout
  - CLI `python -m buddy_host.service health-url`：印一行網址
  - CLI `python -m buddy_host.service require-tailscale`：loopback 時印原因到 stderr、exit 1；否則 exit 0
  - 後兩者讀 `BUDDY_HOST_HOME`（沿用 `default_home()`）

- [ ] **Step 1: 寫失敗的測試**

```python
def test_launch_agent_keys(tmp_path):
    plist = launch_agent(label="t.label", python=Path("/r/host/.venv/bin/python"),
                         host_dir=Path("/r/host"), claude=Path("/opt/homebrew/bin/claude"),
                         buddy_home=None, log_dir=tmp_path, mode_args=["--live"])
    assert plist["Label"] == "t.label"
    assert plist["ProgramArguments"] == ["/r/host/.venv/bin/python", "-m", "buddy_host", "--live"]
    assert plist["WorkingDirectory"] == "/r/host"
    assert plist["RunAtLoad"] is True and plist["KeepAlive"] is True
    assert plist["ThrottleInterval"] == 10
    assert plist["EnvironmentVariables"]["PATH"].split(":")[0] == "/opt/homebrew/bin"
    assert "BUDDY_HOST_HOME" not in plist["EnvironmentVariables"]
    assert plist["EnvironmentVariables"]["PYTHONUNBUFFERED"] == "1"
    assert plist["StandardOutPath"] == str(tmp_path / "host.out.log")
    assert plist["StandardErrorPath"] == str(tmp_path / "host.err.log")

def test_launch_agent_sets_home_when_given(tmp_path): ...  # BUDDY_HOST_HOME == str(home)

def test_plist_cli_output_is_valid_plist(tmp_path, capsys): ...  # plistlib.loads 讀得回、ProgramArguments 尾端是 -- 之後的參數

def test_health_url_ipv4_and_ipv6():
    assert health_url(HostConfig(home=Path("."), listen_host="100.64.0.1", listen_port=8765)) == "http://100.64.0.1:8765/health"
    assert health_url(HostConfig(home=Path("."), listen_host="fd7a:115c:a1e0::1")) == "http://[fd7a:115c:a1e0::1]:8765/health"

@pytest.mark.parametrize("host,loop", [("127.0.0.1", True), ("localhost", True), ("::1", True), ("100.64.0.1", False)])
def test_is_loopback(host, loop): ...

def test_require_tailscale_cli_fails_on_loopback(tmp_path, monkeypatch): ...  # BUDDY_HOST_HOME=tmp_path、無 config → exit 1
```

- [ ] **Step 2: 跑測試確認失敗**：`uv run pytest tests/test_service.py -q` → ImportError。
- [ ] **Step 3: 實作**：PATH = `<claude 所在目錄>:/usr/bin:/bin:/usr/sbin:/sbin`（`claude.parent`，不解析 symlink）；`plistlib.dumps(..., fmt=FMT_XML)`；CLI 用 argparse 子命令。
- [ ] **Step 4: 跑全部主機測試＋ruff**：全綠。
- [ ] **Step 5: Commit**：`feat(host): 產生 launchd plist 與讀取健康檢查網址的 service 模組 (#15)`

### Task 4: `scripts/host-service.sh`

**Files:**
- Create: `scripts/host-service.sh`（可執行）

**Interfaces:**
- Consumes: Task 3 的三個 CLI 子命令
- Produces: `host-service.sh install [--label L] [--home DIR] [--replay-dir DIR]`、`uninstall [--label L]`、`restart [--label L]`、`status [--label L] [--home DIR]`、`logs [--label L] [--home DIR] [-f]`。Task 5 的 `do_service` 呼叫 `install`；Task 5 的 `check_service` 用 `status` 的 exit code（0＝已載入且 `/health` 有回應）。

- [ ] **Step 1: 實作 `install`**，依序（任一步失敗就印原因、exit 1、不留下半成品）：
  1. `python=host/.venv/bin/python` 存在，否則提示先 `cd host && uv sync --group speech`。
  2. `--home` 有給就 export `BUDDY_HOST_HOME`；`log_dir=<home>/logs`。
  3. 非重播模式：`config.toml` 存在；`python -m buddy_host.service require-tailscale` 通過；`claude-token` 去空白後非空（只印長度，不印內容）。重播模式：`--replay-dir` 是存在的資料夾。
  4. `claude="$(command -v claude)"`，找不到就失敗；`env -i HOME="$HOME" PATH="$(dirname "$claude"):/usr/bin:/bin:/usr/sbin:/sbin" "$claude" --version` 成功。
  5. 產生 plist 到暫存檔 → `plutil -lint` → 若 `launchctl print gui/$UID/<label>` 成功就先 `launchctl bootout gui/$UID/<label>` → 放到 `~/Library/LaunchAgents/<label>.plist` → `launchctl bootstrap gui/$UID <plist>`。mode 參數：重播 `--replay-dir DIR`，否則 `--live`。
  6. 輪替：`log_dir` 下任一 log 超過 20 MB 就 `/bin/mv` 成 `.1`（覆蓋舊的 `.1`）。
  7. 最多等 30 秒 `curl -fsS <health-url>`，成功印「已啟動」與網址，失敗印最後 20 行 err log、exit 1（服務留著讓 launchd 繼續重試）。
- [ ] **Step 2: 實作其餘子命令**：`uninstall`＝bootout（沒載入就略過）＋刪 plist，log 保留；`restart`＝輪替後 `launchctl kickstart -k`；`status`＝印 `launchctl print` 的 `state`、`pid`、`runs`、`last exit code` 四行與 `/health` 結果；`logs`＝`tail -n 50`（`-f` 跟隨）兩個 log。
- [ ] **Step 3: 驗證**：`shellcheck scripts/host-service.sh` 無輸出；`scripts/host-service.sh -h` 印說明；`scripts/host-service.sh install --home <沒有 config 的暫存資料夾>`（非重播）在第 3 步失敗、`~/Library/LaunchAgents/com.wm4n.buddy-host.plist` 不存在。
- [ ] **Step 4: Commit**：`feat: launchd 服務的安裝、移除、重啟與狀態腳本 (#15)`

### Task 5: `scripts/setup-home-host.sh`（家裡主機步驟腳本）

**Files:**
- Create: `scripts/setup-home-host.sh`
- Create: `scripts/tests/setup-home-host-check.sh`（shim 測試）

**Interfaces:**
- Consumes: `scripts/host-service.sh install`／`status`（Task 4）、`python -m buddy_host.service health-url`
- Produces: `setup-home-host.sh [--check]`

每一步一組 `check_X`（唯讀，回傳 0＝已完成）與 `do_X`（提示＋動手，做完再跑一次 `check_X`）：

| 步驟 | check（唯讀） | do |
|---|---|---|
| tailscale | `/Applications/Tailscale.app` 存在；`…/MacOS/Tailscale ip -4` 有 `100.` 開頭位址；與 `config.toml` 的 `listen_host` 相同 | 說明安裝、登入、在 Tailscale 設定開「登入時啟動」；位址不同時印出應填的值 |
| filevault | `fdesetup status` 含 `FileVault is Off`（解密中視為未完成並顯示進度） | 指引到「系統設定 → 隱私權與安全性 → FileVault」關閉 |
| autologin | `defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser` 有值 | 指引到「系統設定 → 使用者與群組 → 自動登入」；另建議「鎖定畫面 → 螢幕關閉後要求密碼：立即」 |
| power | `pmset -g` 顯示 `autorestart 1`、`sleep 0`、`disksleep 0`、`womp 1` | 印出 `sudo pmset -a autorestart 1 sleep 0 disksleep 0 womp 1`，使用者按 y 才執行（sudo 密碼自己輸入） |
| service | `host-service.sh status` exit 0 | `host-service.sh install` |
| phone | 無法自動檢查（`--check` 顯示「需人工」） | 印 `health-url`，請使用者關 Wi‑Fi 用 4G＋Tailscale 在 Safari 開啟，回答 y／n；最後建議重開機一次再跑 `--check` |

- [ ] **Step 1: 寫 shim 測試** `scripts/tests/setup-home-host-check.sh`：建暫存 bin 目錄放 `sudo`、`sysadminctl`、`launchctl`、`pmset`、`fdesetup` 的假指令——`launchctl print`、`pmset -g`、`fdesetup status` 照常回應假資料，其餘任何呼叫都把參數寫進 `calls.log` 並 exit 99；`PATH=<shim>:$PATH scripts/setup-home-host.sh --check < /dev/null`；斷言 exit 0、`calls.log` 不存在、輸出含每個步驟名稱各一行。
- [ ] **Step 2: 跑測試確認失敗**：`bash scripts/tests/setup-home-host-check.sh` → 腳本不存在而失敗。
- [ ] **Step 3: 實作** `setup-home-host.sh`：`--check` 只跑全部 `check_*` 並印「✅ 已完成／⬜ 未完成／👤 需人工」表；不帶 `--check` 時逐步：已完成就跳過，未完成就 `do_*`，使用者可按 s 跳過該步。系統指令一律寫不帶路徑的名稱（`sudo`、`pmset`、`fdesetup`、`launchctl`、`sysadminctl`），由 PATH 解析，shim 測試才攔得到。
- [ ] **Step 4: 驗證**：shim 測試通過；`shellcheck scripts/setup-home-host.sh scripts/tests/setup-home-host-check.sh` 無輸出。
- [ ] **Step 5: Commit**：`feat: 家裡主機的互動式步驟腳本，含唯讀 --check (#15)`

### Task 6: `scripts/testflight.sh`

**Files:**
- Create: `scripts/testflight.sh`

**Interfaces:**
- Produces: `testflight.sh [--check] [--build-number N]`

步驟（同樣 `check_*`／`do_*`，`--check` 只跑 check、不建置、不開任何 App）：

1. **team**：從 `app/ios/Runner.xcodeproj/project.pbxproj` 取 `DEVELOPMENT_TEAM` 的唯一值（不只一個就失敗並列出）；`defaults export com.apple.dt.Xcode -` 交給 `python3 -I` 用 `plistlib` 找 `IDEProvisioningTeamByIdentifier` 裡該 teamID 的 `isFreeProvisioningTeam`，必須是 `0`；`security find-identity -v -p codesigning` 有含該 teamID 的身分。沒有身分時的 do：指引 Xcode → Settings → Accounts → Manage Certificates → 新增 Apple Distribution。
2. **asc-app**：需人工；do：開 `https://appstoreconnect.apple.com/apps`，確認有 bundle ID `com.wm4n.buddyTour` 的 App（沒有就新增），使用者回答 y。
3. **phrases**：`app/assets/phrases/` 有 `.wav`；do：問 y 後跑 `scripts/install-phrases.sh`。
4. **build**：建置號預設 `date +%y%m%d%H%M`（一定比上次大），`--build-number` 可覆蓋；`cd app && flutter build ipa --release --build-number <N>`；找出 `app/build/ios/ipa/*.ipa`。
5. **upload**：`/Applications/Transporter.app` 存在就 `open -a Transporter <ipa>`，否則指引從 Mac App Store 安裝；使用者自己登入上傳後回答 y。
6. **testers**：指引 App Store Connect → TestFlight → 內部測試加自己、回答出口合規問題（本 App 未使用非豁免加密）、手機裝 TestFlight 安裝。

- [ ] **Step 1: 實作**。
- [ ] **Step 2: 驗證**：`shellcheck` 無輸出；在 M3 上 `scripts/testflight.sh --check`（本分支 pbxproj 仍是 `83H7BFDF44`，預期 team 顯示該 ID 並依 Xcode 資料判斷；#45 合併 rebase 後應顯示 `NFJKB548U7` 付費）——記錄實際輸出。
- [ ] **Step 3: Commit**：`feat: TestFlight 上傳的互動式步驟腳本 (#15)`

### Task 7: 文件

**Files:**
- Modify: `docs/home-mac-setup.md` 第 5 節（避開 PR #40 改到的第 1、3、4、7、9 節）
- Modify: `tasks/todo.md`（新增 #15 段落）

- [ ] **Step 1:** 第 5 節改名「常駐、不睡眠、斷電自動開機」：先跑 `scripts/setup-home-host.sh`（可先 `--check` 看狀態）；常駐後怎麼看狀態與 log（`host-service.sh status`／`logs`）；改上限＝改 `config.toml` 的 `max_llm_calls` 再 `host-service.sh restart`；要手動跑重播模式先 `host-service.sh uninstall`（同一個 port）；FileVault 關閉＋自動登入的取捨一句話。
- [ ] **Step 2:** `tasks/todo.md` 加「#15 主機常駐（2026-12，分支 `feat/host-resident`）」段落，結構照 #36 段落（做了什麼、偏離設計之處、驗證）。驗證數字在 Task 8 填。
- [ ] **Step 3: Commit**：`docs: 家裡主機改用步驟腳本設定常駐 (#15)`

### Task 8: M3 上的整合驗證（不呼叫 Claude）

**Files:** 無新檔；結果寫進 `tasks/todo.md`（Task 7 的段落）。

暫存家目錄 `H=<scratchpad>/buddy-home`：`config.toml` 寫 `listen_host = "127.0.0.1"`、`listen_port = 18765`；label `com.wm4n.buddy-host.test`；重播資料夾 `~/.buddy-host/out/narrations`（唯讀使用）。

- [ ] **Step 1: 安裝**：`scripts/host-service.sh install --label com.wm4n.buddy-host.test --home "$H" --replay-dir ~/.buddy-host/out/narrations` → 印「已啟動」；`plutil -lint ~/Library/LaunchAgents/com.wm4n.buddy-host.test.plist` OK；plist 內 `ProgramArguments[0]` 是絕對路徑。
- [ ] **Step 2: 重複安裝**：同一指令再跑一次 → 成功（Review Focus 3）。
- [ ] **Step 3: 自動重啟**：記下 `status` 的 pid → `kill <pid>` → 15 秒內 `status` 顯示新 pid 且 `/health` 有回應。
- [ ] **Step 4: 綁不到位址會一直重試**：`uninstall` → 用 `python3 -m http.server 18765 --bind 127.0.0.1` 占住 port → `install`（預期 30 秒內等不到 health、exit 1）→ 等 30 秒，`status` 的 `runs` 增加且仍為已載入 → 停掉占用 → 15 秒內 `/health` 有回應（Review Focus 1）。
- [ ] **Step 5: 正式安裝擋 loopback**：`scripts/host-service.sh install --label com.wm4n.buddy-host.test2 --home "$H"`（非重播）→ exit 1、訊息提到 Tailscale、`~/Library/LaunchAgents/com.wm4n.buddy-host.test2.plist` 不存在（Review Focus 4）。
- [ ] **Step 6: 移除**：`uninstall --label com.wm4n.buddy-host.test` → `launchctl print gui/$UID/com.wm4n.buddy-host.test` 失敗、plist 已刪；`ls ~/Library/LaunchAgents | grep buddy` 無輸出。
- [ ] **Step 7: 唯讀檢查**：`scripts/setup-home-host.sh --check` 在 M3 上跑完、exit 0；把各步狀態記下（預期 tailscale 未完成、filevault 依公司設定）。之後 `git status` 與 `pmset -g` 前後一致。
- [ ] **Step 8: 全部測試**：`cd host && uv run pytest -q && uv run ruff check . && uv run ruff format --check .`；`bash scripts/tests/setup-home-host-check.sh`；`shellcheck scripts/*.sh scripts/tests/*.sh`。數字填進 `tasks/todo.md`。
- [ ] **Step 9: Commit**：`docs: 記錄 #15 在 M3 上的驗證結果`

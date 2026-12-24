#!/usr/bin/env bash
# 把 App 上傳成 TestFlight 內部測試版的步驟腳本（在開發用的筆電上跑）。
# 用法：scripts/testflight.sh [--check] [--build-number N]
#   --check           只列出每一步的狀態，不建置、不開任何 App、不等輸入
#   --build-number N  指定建置號；預設用時間（yyDDDHHMM，DDD 是一年中的第幾天），一定比上一次大
# 步驟：team → asc-app → phrases → build → upload → testers
# Apple ID 與 App Store Connect 的登入都由你自己操作；這支腳本不處理任何帳號或金鑰。
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
app_dir="$root/app"
pbxproj="$app_dir/ios/Runner.xcodeproj/project.pbxproj"
phrases_dir="$app_dir/assets/phrases"
ipa_dir="$app_dir/build/ios/ipa"
bundle_id="com.wm4n.buddyTour"
check_only=0
build_number=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) check_only=1; shift ;;
    --build-number) build_number="$2"; shift 2 ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "不認得的參數：$1" >&2; exit 1 ;;
  esac
done

steps=(team asc-app phrases build upload testers)
DONE=0 TODO=1 MANUAL=2
team_note=""

# ---- 唯讀的檢查 ----

project_team() {  # pbxproj 裡唯一的 DEVELOPMENT_TEAM；不只一個就印全部
  sed -n 's/.*DEVELOPMENT_TEAM = \([A-Z0-9]*\);.*/\1/p' "$pbxproj" | sort -u
}

team_is_paid() {  # Xcode 存的團隊資料：isFreeProvisioningTeam = 0 才能上傳 TestFlight
  defaults export com.apple.dt.Xcode - 2>/dev/null | python3 -I -c '
import plistlib, sys
team = sys.argv[1]
prefs = plistlib.loads(sys.stdin.buffer.read())
for teams in prefs.get("IDEProvisioningTeamByIdentifier", {}).values():
    for t in teams:
        if t.get("teamID") == team:
            sys.exit(0 if not t.get("isFreeProvisioningTeam", True) else 1)
sys.exit(2)
' "$1"
}

check_team() {
  local teams team rc=0
  teams="$(project_team)"
  if [[ -z "$teams" ]]; then
    team_note="pbxproj 裡沒有 DEVELOPMENT_TEAM"; return $TODO
  fi
  if [[ "$(wc -l <<< "$teams" | tr -d ' ')" -ne 1 ]]; then
    team_note="pbxproj 裡有多個團隊：$(tr '\n' ' ' <<< "$teams")"; return $TODO
  fi
  team="$teams"
  team_is_paid "$team" || rc=$?
  case "$rc" in
    0) ;;
    1) team_note="團隊 ${team} 是免費的個人團隊，不能上傳 TestFlight"; return $TODO ;;
    *) team_note="Xcode 裡找不到團隊 ${team}（在 Xcode → Settings → Accounts 登入該帳號）"; return $TODO ;;
  esac
  if ! security find-identity -v -p codesigning 2>/dev/null | grep -q "Apple Distribution: .*(${team})"; then
    team_note="團隊 ${team} 是付費團隊，但這台沒有它的 Apple Distribution 憑證"; return $TODO
  fi
  team_note="團隊 ${team}（付費），有 Apple Distribution 憑證"
  return $DONE
}

check_asc_app() { return $MANUAL; }

check_phrases() {
  compgen -G "$phrases_dir/*.wav" >/dev/null && return $DONE
  return $TODO
}

check_build() { return $MANUAL; }
check_upload() { return $MANUAL; }
check_testers() { return $MANUAL; }

describe() {
  case "$1" in
    team) echo "簽章團隊是付費 Apple Developer 帳號，且有發佈憑證：${team_note}" ;;
    asc-app) echo "App Store Connect 有 ${bundle_id} 的 App" ;;
    phrases) echo "固定短句在 app/assets/phrases/（被 git 忽略，要在這台存在）" ;;
    build) echo "flutter build ipa --release（每次上傳都要重新建置）" ;;
    upload) echo "用 Transporter 上傳 .ipa" ;;
    testers) echo "TestFlight 內部測試加自己、手機用 TestFlight 安裝" ;;
  esac
}

run_check() {
  local step="$1" rc=0
  "check_${step//-/_}" || rc=$?
  case "$rc" in
    0) echo "✅ [$step] 已完成：$(describe "$step")" ;;
    2) echo "👤 [$step] 需人工：$(describe "$step")" ;;
    *) echo "⬜ [$step] 未完成：$(describe "$step")" ;;
  esac
  return "$rc"
}

# ---- 會動手的步驟 ----

pause() { read -r -p "${1:-做完後按 Enter 繼續…}" _ || true; }
confirm() {
  local answer
  read -r -p "$1 [y/N] " answer || return 1
  [[ "$answer" == [yY] ]]
}

do_team() {
  cat <<'EOF'
  1. 打開 Xcode → Settings → Accounts，登入你的付費 Apple Developer 帳號
  2. 選該帳號 → Manage Certificates… → 左下角「+」→ Apple Distribution
  3. pbxproj 的 DEVELOPMENT_TEAM 要是這個付費團隊（PR #45 已改成 NFJKB548U7）
EOF
  pause
}

do_asc_app() {
  echo "  打開 App Store Connect：確認有 bundle ID ${bundle_id} 的 App，沒有就按「+ 新增 App」建立。"
  open "https://appstoreconnect.apple.com/apps" 2>/dev/null || true
  confirm "  App 已經在了嗎？" || { echo "  建好之後再跑一次這支腳本。"; exit 1; }
}

do_phrases() {
  if confirm "  執行 scripts/install-phrases.sh 安裝固定短句？"; then
    "$here/install-phrases.sh"
  fi
}

built_ipa=""

newest_ipa() {
  local f newest=""
  for f in "$ipa_dir"/*.ipa; do
    [[ -e "$f" ]] || continue
    if [[ -z "$newest" || "$f" -nt "$newest" ]]; then newest="$f"; fi
  done
  printf '%s' "$newest"
}

do_build() {
  # 最多 9 位數，留在 32 位元整數範圍內；同一分鐘內建兩次才會撞號
  local number="${build_number:-$(date +%y%j%H%M)}"
  echo "  建置號：${number}"
  (cd "$app_dir" && flutter build ipa --release --build-number "$number")
  built_ipa="$(newest_ipa)"
  [[ -n "$built_ipa" ]] || { echo "  ✗ 在 ${ipa_dir} 找不到 .ipa" >&2; exit 1; }
  echo "  ✓ ${built_ipa}"
}

do_upload() {
  local ipa="${built_ipa:-$(newest_ipa)}"
  [[ -n "$ipa" ]] || { echo "  ✗ 還沒有 .ipa，先做 build 這一步" >&2; return; }
  if [[ -d /Applications/Transporter.app ]]; then
    echo "  用 Transporter 開啟 ${ipa}，登入後按「交付」。"
    open -a Transporter "$ipa"
  else
    echo "  先從 Mac App Store 安裝 Transporter，再把 ${ipa} 拖進去上傳。"
  fi
  pause "  上傳完成後按 Enter…"
}

do_testers() {
  cat <<'EOF'
  1. App Store Connect → 你的 App → TestFlight：建置處理完（約 10～30 分鐘）後，
     回答出口合規問題（這個 App 只用系統提供的 HTTPS，沒有自己實作加密）
  2. 「內部測試」建立群組，把自己加進去
  3. iPhone 安裝 TestFlight App，用同一個 Apple ID 登入後安裝
EOF
  pause
}

# ---- 主流程 ----

if [[ "$check_only" -eq 1 ]]; then
  for step in "${steps[@]}"; do
    run_check "$step" || true
  done
  exit 0
fi

for step in "${steps[@]}"; do
  echo
  rc=0
  run_check "$step" || rc=$?
  [[ "$rc" -eq "$DONE" ]] && continue
  answer=""
  read -r -p "  按 Enter 開始這一步，輸入 s 跳過：" answer || true
  [[ "$answer" == [sS] ]] && continue
  "do_${step//-/_}"
  case "$step" in team|phrases) run_check "$step" || true ;; esac
done
echo
echo "完成。之後每次上傳，從 build 這一步開始即可。"

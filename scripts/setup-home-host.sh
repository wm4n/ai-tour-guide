#!/usr/bin/env bash
# 家裡主機（M6）常駐設定的步驟腳本：一步一步帶你做完，做過的步驟自動跳過。
# 用法：scripts/setup-home-host.sh [--check]
#   --check  只列出每一步的狀態，不改任何設定、不等輸入（在別台機器上也可以放心跑）
# 步驟：tailscale → filevault → autologin → power → service → phone
# 需要密碼或登入的地方都由你自己輸入；這支腳本不代填。
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
python="$root/host/.venv/bin/python"
host_service="$here/host-service.sh"
tailscale_bin="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
check_only=0

case "${1:-}" in
  --check) check_only=1 ;;
  -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  "") ;;
  *) echo "不認得的參數：$1" >&2; exit 1 ;;
esac

steps=(tailscale filevault autologin power service phone)
DONE=0 TODO=1 MANUAL=2

health_url() { "$python" -m buddy_host.service health-url 2>/dev/null; }

# ---- 唯讀的檢查：回傳 DONE／TODO／MANUAL ----

check_tailscale() {
  [[ -x "$tailscale_bin" ]] || return $TODO
  local ip
  ip="$("$tailscale_bin" ip -4 2>/dev/null | head -n 1)" || return $TODO
  [[ "$ip" == 100.* ]] || return $TODO
  [[ "$(health_url)" == "http://${ip}:"* ]] || return $TODO
  return $DONE
}

check_filevault() {
  fdesetup status 2>/dev/null | grep -q "FileVault is Off" && return $DONE
  return $TODO
}

check_autologin() {
  defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser >/dev/null 2>&1 && return $DONE
  return $TODO
}

check_power() {
  local settings
  settings="$(pmset -g 2>/dev/null)" || return $TODO
  local key want got
  for pair in autorestart:1 sleep:0 disksleep:0 womp:1; do
    key="${pair%%:*}" want="${pair##*:}"
    got="$(awk -v k="$key" '$1 == k { print $2; exit }' <<< "$settings")"
    [[ "$got" == "$want" ]] || return $TODO
  done
  return $DONE
}

check_service() {
  "$host_service" status >/dev/null 2>&1 && return $DONE
  return $TODO
}

check_phone() { return $MANUAL; }

describe() {
  case "$1" in
    tailscale) echo "Tailscale 已登入，且 config.toml 的 listen_host 是這台的 100.x 位址" ;;
    filevault) echo "FileVault 已關閉（斷電重開才不會卡在輸入密碼的畫面）" ;;
    autologin) echo "開機自動登入（LaunchAgent 要登入後才會跑）" ;;
    power) echo "斷電恢復自動開機、接電源不睡眠、網路喚醒（autorestart 1、sleep 0、disksleep 0、womp 1）" ;;
    service) echo "Buddy Host 以 launchd 常駐，且 /health 有回應" ;;
    phone) echo "iPhone 走 4G＋Tailscale 連得到主機" ;;
  esac
}

run_check() {  # 印一行狀態，回傳檢查結果
  local step="$1" rc=0
  "check_$step" || rc=$?
  case "$rc" in
    0) echo "✅ [$step] 已完成：$(describe "$step")" ;;
    2) echo "👤 [$step] 需人工：$(describe "$step")" ;;
    *) echo "⬜ [$step] 未完成：$(describe "$step")" ;;
  esac
  return "$rc"
}

# ---- 會動手的步驟（只在不帶 --check 時執行） ----

pause() { read -r -p "${1:-做完後按 Enter 繼續…}" _ || true; }
confirm() {
  local answer
  read -r -p "$1 [y/N] " answer || return 1
  [[ "$answer" == [yY] ]]
}

do_tailscale() {
  cat <<'EOF'
  1. 沒裝的話，在你自己的終端機執行（要輸入 sudo 密碼）：brew install --cask tailscale-app
  2. 打開 Tailscale App，用和 iPhone 同一個帳號登入
  3. 在 Tailscale 的設定裡打開「Launch at login（登入時啟動）」
EOF
  local ip
  ip="$("$tailscale_bin" ip -4 2>/dev/null | head -n 1 || true)"
  if [[ "$ip" == 100.* ]]; then
    echo "  這台的 Tailscale 位址：${ip}"
    echo "  確認 ~/.buddy-host/config.toml 的 listen_host = \"${ip}\"（目前的健康檢查網址：$(health_url)）"
  fi
  pause
}

do_filevault() {
  cat <<'EOF'
  到「系統設定 → 隱私權與安全性 → FileVault」按「關閉」。解密會在背景跑一段時間，期間可以繼續後面的步驟。
  取捨：Mac 被偷走時，磁碟上的 claude-token 與參考聲音讀得到（token 可以撤銷重發）。
EOF
  open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension" 2>/dev/null || true
  pause
  fdesetup status || true
}

do_autologin() {
  cat <<'EOF'
  到「系統設定 → 使用者與群組 → 自動登入」選你的帳號（FileVault 關閉後才選得到）。
  建議同時到「鎖定畫面」把「螢幕保護程式啟動或螢幕關閉後要求密碼」設成「立即」：
  自動登入後的桌面會在螢幕關閉時鎖上，常駐服務不受影響。
EOF
  open "x-apple.systempreferences:com.apple.Users-Groups-Settings.extension" 2>/dev/null || true
  pause
}

do_power() {
  local command="sudo pmset -a autorestart 1 sleep 0 disksleep 0 womp 1"
  echo "  要執行：${command}（螢幕仍可以關，sudo 密碼由你輸入）"
  if confirm "  現在執行？"; then
    sudo pmset -a autorestart 1 sleep 0 disksleep 0 womp 1
  fi
}

do_service() {
  "$host_service" install || true
}

do_phone() {
  echo "  拿起 iPhone：關掉 Wi‑Fi、打開 Tailscale，用 Safari 開 $(health_url)"
  if confirm "  看得到回應嗎？"; then
    echo "  👍 最後建議重開機一次，回來後再跑 scripts/setup-home-host.sh --check，確認全部自動恢復。"
  else
    echo "  看不到時：確認手機與 Mac 的 Tailscale 都開著、同一個帳號；scripts/host-service.sh status 看主機狀態。"
  fi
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
  "do_$step"
  [[ "$step" == phone ]] || run_check "$step" || true
done
echo
echo "完成。可以隨時用 scripts/setup-home-host.sh --check 看狀態。"

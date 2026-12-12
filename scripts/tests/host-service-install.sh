#!/usr/bin/env bash
# host-service.sh install 的正式路徑（不帶 --home），用 macOS 內建的 /bin/bash（3.2）執行：
# 暫存 HOME、假的 launchctl／claude／curl，真的 plutil 與 host/.venv 的 python。不碰真實的 launchd。
# 用法：bash scripts/tests/host-service-install.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
script="$(dirname "$here")/host-service.sh"
work="$(mktemp -d -t host-service-install)"
trap '/bin/rm -rf "$work"' EXIT
secret="sk-test-secret-should-not-leak"

fail() { echo "FAIL: $*"; [[ -f "$work/out.txt" ]] && { echo "--- 輸出 ---"; cat "$work/out.txt"; }; exit 1; }

setup() {  # listen_host token loaded(0/1)
  /bin/rm -rf "${work:?}/home" "${work:?}/bin"
  mkdir -p "$work/home/.buddy-host" "$work/bin"
  printf 'listen_host = "%s"\nlisten_port = 18799\n' "$1" > "$work/home/.buddy-host/config.toml"
  printf '%s\n' "$2" > "$work/home/.buddy-host/claude-token"
  : > "$work/calls.log"
  [[ "$3" -eq 1 ]] && : > "$work/loaded"
  [[ "$3" -eq 1 ]] || /bin/rm -f "$work/loaded"
  cat > "$work/bin/launchctl" <<EOF
#!/bin/bash
echo "launchctl \$1" >> "$work/calls.log"
case "\$1" in
  print) [[ -e "$work/loaded" ]] ;;
  bootout) /bin/rm -f "$work/loaded" ;;
  bootstrap) : > "$work/loaded" ;;
  *) exit 99 ;;
esac
EOF
  printf '#!/bin/bash\necho "2.0.0 (Claude Code)"\n' > "$work/bin/claude"
  printf '#!/bin/bash\nexit 0\n' > "$work/bin/curl"
  chmod +x "$work/bin/"*
}

run_install() {
  local status=0
  env -u BUDDY_HOST_HOME HOME="$work/home" PATH="$work/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
    /bin/bash "$script" install > "$work/out.txt" 2>&1 || status=$?
  echo "$status"
}

plist="$work/home/Library/LaunchAgents/com.wm4n.buddy-host.plist"

# 1. 正式安裝、尚未載入：產生 plist、bootstrap，token 不外洩
setup "100.64.0.1" "$secret" 0
status="$(run_install)"
[[ "$status" -eq 0 ]] || fail "正式安裝結束碼 ${status}（預期 0）"
[[ -f "$plist" ]] || fail "沒有產生 plist"
plutil -extract ProgramArguments json -o - "$plist" | grep -q -- '"--live"' || fail "plist 不是 --live"
if plutil -extract EnvironmentVariables.BUDDY_HOST_HOME raw -o - "$plist" >/dev/null 2>&1; then
  fail "沒帶 --home 卻寫了 BUDDY_HOST_HOME"
fi
grep -q "launchctl bootstrap" "$work/calls.log" || fail "沒有呼叫 bootstrap"
if grep -q "$secret" "$work/out.txt" "$plist"; then fail "token 內容外洩到輸出或 plist"; fi

# 2. 已載入時再裝：bootout 要在 bootstrap 之前
setup "100.64.0.1" "$secret" 1
status="$(run_install)"
[[ "$status" -eq 0 ]] || fail "重複安裝結束碼 ${status}（預期 0）"
order="$(grep -E 'launchctl (bootout|bootstrap)' "$work/calls.log" | tr '\n' ' ')"
[[ "$order" == "launchctl bootout launchctl bootstrap " ]] || fail "呼叫順序：${order}"

# 3. 設定還綁 loopback：擋下、不寫 plist、不 bootstrap
setup "127.0.0.1" "$secret" 0
status="$(run_install)"
[[ "$status" -ne 0 ]] || fail "loopback 設定卻安裝成功"
[[ ! -e "$plist" ]] || fail "loopback 被擋下卻留下 plist"
if grep -q "launchctl bootstrap" "$work/calls.log"; then fail "loopback 被擋下卻呼叫了 bootstrap"; fi
grep -q "Tailscale" "$work/out.txt" || fail "沒有說明要改成 Tailscale 位址"

# 4. token 是空白：擋下、不寫 plist
setup "100.64.0.1" "   " 0
status="$(run_install)"
[[ "$status" -ne 0 ]] || fail "token 空白卻安裝成功"
[[ ! -e "$plist" ]] || fail "token 空白卻留下 plist"

echo "PASS: 正式安裝（/bin/bash $(/bin/bash -c 'echo $BASH_VERSION')）四種情況"

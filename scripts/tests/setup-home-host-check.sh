#!/usr/bin/env bash
# setup-home-host.sh --check 必須唯讀：不得呼叫 sudo、sysadminctl、pmset／fdesetup 的寫入、
# launchctl 的 bootstrap／bootout／kickstart，也不讀標準輸入。
# 做法：用假指令蓋掉這些名稱，唯讀的用法回假資料，其餘任何呼叫都寫進 calls.log 並 exit 99。
# 用法：bash scripts/tests/setup-home-host-check.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
script="$(dirname "$here")/setup-home-host.sh"
work="$(mktemp -d -t setup-home-host-check)"
trap '/bin/rm -rf "$work"' EXIT
shim="$work/bin"
log="$work/calls.log"
mkdir -p "$shim"

forbid() {  # 名稱 [允許的第一個參數 回應的內容]
  local name="$1" allowed="${2:-}" reply="${3:-}"
  cat > "$shim/$name" <<EOF
#!/bin/bash
if [[ -n "$allowed" && "\${1:-}" == "$allowed" ]]; then
  printf '%b' "$reply"
  exit 0
fi
echo "$name \$*" >> "$log"
exit 99
EOF
  chmod +x "$shim/$name"
}

forbid sudo
forbid sysadminctl
forbid launchctl print ""          # print 照常（回空、exit 0 也無妨：之後 /health 仍會失敗）
forbid pmset -g "System-wide power settings:\n Currently in use:\n sleep                1\n autorestart          0\n"
forbid fdesetup status "FileVault is On.\n"

out="$work/out.txt"
status=0
PATH="$shim:$PATH" "$script" --check < /dev/null > "$out" 2>&1 || status=$?

fail() { echo "FAIL: $*"; echo "--- 輸出 ---"; cat "$out"; exit 1; }

[[ "$status" -eq 0 ]] || fail "--check 結束碼 ${status}（預期 0）"
[[ ! -e "$log" ]] || fail "--check 呼叫了被禁止的指令：$(cat "$log")"
for step in tailscale filevault autologin power service phone; do
  count="$(grep -c "\[$step\]" "$out" || true)"
  [[ "$count" -eq 1 ]] || fail "輸出裡 [$step] 出現 $count 次（預期 1）"
done
grep -q "\[filevault\].*未完成" "$out" || fail "FileVault 開著時應顯示未完成"
grep -q "\[power\].*未完成" "$out" || fail "autorestart 0 時電源應顯示未完成"
echo "PASS: --check 唯讀，六個步驟都有列出"

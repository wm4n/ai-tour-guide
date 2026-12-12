#!/usr/bin/env bash
# testflight.sh --check 必須唯讀：不建置（flutter、xcodebuild）、不開任何 App（open）、
# 不跑 install-phrases.sh，也不讀標準輸入。
# 用法：bash scripts/tests/testflight-check.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
script="$(dirname "$here")/testflight.sh"
work="$(mktemp -d -t testflight-check)"
trap '/bin/rm -rf "$work"' EXIT
shim="$work/bin"
log="$work/calls.log"
mkdir -p "$shim"

for name in flutter xcodebuild open; do
  printf '#!/bin/bash\necho "%s $*" >> "%s"\nexit 99\n' "$name" "$log" > "$shim/$name"
  chmod +x "$shim/$name"
done

out="$work/out.txt"
status=0
PATH="$shim:$PATH" "$script" --check < /dev/null > "$out" 2>&1 || status=$?

fail() { echo "FAIL: $*"; echo "--- 輸出 ---"; cat "$out"; exit 1; }

[[ "$status" -eq 0 ]] || fail "--check 結束碼 ${status}（預期 0）"
[[ ! -e "$log" ]] || fail "--check 呼叫了被禁止的指令：$(cat "$log")"
for step in team asc-app phrases build upload testers; do
  count="$(grep -c "\[$step\]" "$out" || true)"
  [[ "$count" -eq 1 ]] || fail "輸出裡 [$step] 出現 ${count} 次（預期 1）"
done
echo "PASS: --check 唯讀，六個步驟都有列出"

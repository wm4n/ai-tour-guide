#!/usr/bin/env bash
# 以 launchd（LaunchAgent）常駐 Buddy Host：登入後自動啟動、結束就重啟。
# 用法：scripts/host-service.sh <install|uninstall|restart|status|logs> [選項]
#   install   [--label L] [--home DIR] [--replay-dir DIR]   產生 plist、事前檢查、載入並等 /health
#   uninstall [--label L]                                   停止並移除 plist（log 保留）
#   restart   [--label L] [--home DIR]                      重啟（log 過大先輪替）
#   status    [--label L] [--home DIR]                      狀態；已載入且 /health 有回應時 exit 0
#   logs      [--label L] [--home DIR] [-f]                 最後 50 行 log（-f 持續跟隨；內容是主機自己輪替的 host.log）
# 預設 label com.wm4n.buddy-host、主機家目錄 ~/.buddy-host；不給 --replay-dir 就是真實模式（--live）。
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
host_dir="$root/host"
python="$host_dir/.venv/bin/python"
label="com.wm4n.buddy-host"
replay_dir=""
follow=0
home_given=0
domain="gui/$(id -u)"
max_log_bytes=$((20 * 1024 * 1024))

usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; }
die() { echo "✗ $*" >&2; exit 1; }

command="${1:-}"
[[ -n "$command" ]] || { usage; exit 1; }
shift
case "$command" in -h|--help) usage; exit 0 ;; esac

while [[ $# -gt 0 ]]; do
  case "$1" in
    --label) label="$2"; shift 2 ;;
    --home) export BUDDY_HOST_HOME="$2"; home_given=1; shift 2 ;;
    --replay-dir) replay_dir="$2"; shift 2 ;;
    -f) follow=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "不認得的參數：$1" ;;
  esac
done

buddy_home="${BUDDY_HOST_HOME:-$HOME/.buddy-host}"
log_dir="$buddy_home/logs"
plist_path="$HOME/Library/LaunchAgents/$label.plist"

service() { "$python" -m buddy_host.service "$@"; }
is_loaded() { launchctl print "$domain/$label" >/dev/null 2>&1; }

require_python() {
  [[ -x "$python" ]] || die "找不到 ${python}；先在 host/ 執行 uv sync --group speech"
}

rotate_logs() {
  local log
  for log in "$log_dir"/host.out.log "$log_dir"/host.err.log; do
    if [[ -f "$log" ]] && (( $(stat -f %z "$log") > max_log_bytes )); then
      /bin/mv -f "$log" "$log.1"
    fi
  done
}

health_ok() { curl -fsS --max-time 2 "$1" >/dev/null 2>&1; }

wait_unloaded() {
  for _ in $(seq 1 20); do
    is_loaded || return 0
    sleep 0.5
  done
  die "$label 停不下來（launchctl bootout 之後仍在）"
}

cmd_install() {
  require_python
  local mode_args claude path_env token_len tmp url

  # 1. 模式與設定
  if [[ -n "$replay_dir" ]]; then
    [[ -d "$replay_dir" ]] || die "重播資料夾不存在：$replay_dir"
    mode_args=(--replay-dir "$replay_dir")
  else
    [[ -f "$buddy_home/config.toml" ]] || die "找不到 $buddy_home/config.toml（見 docs/home-mac-setup.md 第 4 節）"
    service require-tailscale
    token_len="$(tr -d '[:space:]' < "$buddy_home/claude-token" 2>/dev/null | wc -c | tr -d ' ')" || token_len=0
    [[ "${token_len:-0}" -gt 0 ]] || die "$buddy_home/claude-token 不存在或是空的（先 claude setup-token）"
    echo "✓ claude-token：長度 $token_len"
    mode_args=(--live)
  fi

  # 2. claude 在 launchd 的 PATH 底下跑得起來（--version 不耗額度）
  claude="$(command -v claude)" || die "找不到 claude 指令（見 docs/home-mac-setup.md 第 1 節）"
  path_env="$(dirname "$claude"):/usr/bin:/bin:/usr/sbin:/sbin"
  env -i HOME="$HOME" PATH="$path_env" "$claude" --version >/dev/null \
    || die "用 launchd 的 PATH（${path_env}）跑不起 $claude --version"
  echo "✓ claude：$claude"

  # 3. 產生 plist，lint 過才換上
  mkdir -p "$log_dir" "$(dirname "$plist_path")"
  tmp="$(mktemp -t buddy-host-plist)"
  # macOS 內建的 bash 3.2 在 set -u 下展開空陣列會報錯，所以只往一定非空的陣列追加
  local plist_args=(--label "$label" --python "$python" --host-dir "$host_dir"
    --claude "$claude" --log-dir "$log_dir")
  if [[ "$home_given" -eq 1 || -n "${BUDDY_HOST_HOME:-}" ]]; then
    plist_args+=(--buddy-home "$buddy_home")
  fi
  service plist "${plist_args[@]}" -- "${mode_args[@]}" > "$tmp"
  plutil -lint "$tmp" >/dev/null || { /bin/rm -f "$tmp"; die "產生的 plist 格式不對"; }

  if is_loaded; then
    echo "… 先停掉已載入的 $label"
    launchctl bootout "$domain/$label" || true
    wait_unloaded
  fi
  rotate_logs
  /bin/mv -f "$tmp" "$plist_path"
  launchctl bootstrap "$domain" "$plist_path"
  echo "✓ 已載入 ${label}（${plist_path}）"

  # 4. 等 /health。真實模式要先載入語音模型才開始聽 port，等久一點
  local health_wait=30
  [[ " ${mode_args[*]} " == *" --live "* ]] && health_wait=120
  url="$(service health-url)"
  for _ in $(seq 1 "$health_wait"); do
    if health_ok "$url"; then
      echo "✓ 已啟動：$url"
      return 0
    fi
    sleep 1
  done
  echo "✗ ${health_wait} 秒內 $url 沒有回應。主機可能還在載入，稍後用 status 再看；若已結束，launchd 會每 10 秒重試。最近的 log：" >&2
  # host.err.log 只有連日誌都還沒設定好就失敗的錯誤（例如套件沒裝）
  tail -n 20 "$log_dir/host.log" "$log_dir/host.err.log" >&2 2>/dev/null || true
  exit 1
}

cmd_uninstall() {
  if is_loaded; then
    launchctl bootout "$domain/$label" || true
    wait_unloaded
    echo "✓ 已停止 $label"
  else
    echo "· $label 沒有載入"
  fi
  if [[ -f "$plist_path" ]]; then
    /bin/rm -f "$plist_path"
    echo "✓ 已刪除 ${plist_path}（log 保留在 ${log_dir}）"
  fi
}

cmd_restart() {
  is_loaded || die "$label 沒有載入；先 install"
  rotate_logs
  launchctl kickstart -k "$domain/$label"
  echo "✓ 已重啟 $label"
}

cmd_status() {
  require_python
  local url loaded=0 healthy=0
  if is_loaded; then
    loaded=1
    echo "${label}：已載入"
    launchctl print "$domain/$label" \
      | grep -E '^[[:space:]]*(state|pid|runs|last exit code) = ' | sed 's/^[[:space:]]*/  /' || true
  else
    echo "${label}：沒有載入"
  fi
  url="$(service health-url)"
  if health_ok "$url"; then
    healthy=1
    echo "/health：有回應（${url}）"
  else
    echo "/health：沒有回應（${url}）"
  fi
  [[ "$loaded" -eq 1 && "$healthy" -eq 1 ]]
}

cmd_logs() {
  # host.err.log：連日誌都還沒設定好就失敗的錯誤；放前面，最後看到的才是主要的 host.log
  local logs=("$log_dir/host.err.log" "$log_dir/host.log")
  if [[ "$follow" -eq 1 ]]; then
    tail -n 50 -F "${logs[@]}"
  elif [[ -f "$log_dir/host.log" || -f "$log_dir/host.err.log" ]]; then
    tail -n 50 "${logs[@]}" 2>/dev/null || true  # 其中一個可能還不存在
  else
    echo "還沒有 log（${log_dir}）"
  fi
}

case "$command" in
  install) cmd_install ;;
  uninstall) cmd_uninstall ;;
  restart) cmd_restart ;;
  status) cmd_status ;;
  logs) cmd_logs ;;
  *) usage; die "不認得的子命令：$command" ;;
esac

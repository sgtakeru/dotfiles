#!/bin/bash
set -euo pipefail

agent=${1:?agent name required}
shift

wait_status() {
  herdr agent "$@" --timeout 7200000 | jq -er '.result.agent.agent_status // error(.error.code // "missing agent status")'
}

case "${1:-}" in
  --prompt) status=$(wait_status prompt "$agent" "${2:?prompt required}" --wait) ;;
  --after-input) status=$(wait_status wait "$agent" --until working --until blocked) ;;
  '') status=$(wait_status wait "$agent") ;;
  *) exit 2 ;;
esac

while true; do
  case "$status" in
    blocked)
      herdr notification show "$agent が回答待ちです" --sound request >/dev/null
      # 通常の wait は同じダイアログで即座に戻る。回答直後に完了する場合も拾う。
      status=$(wait_status wait "$agent" --until working --until 'done' --until idle)
      ;;
    working) status=$(wait_status wait "$agent") ;;
    done|idle) printf '%s\n' "$status"; exit 0 ;;
    *) printf '%s: %s\n' "$agent" "$status" >&2; exit 1 ;;
  esac
done

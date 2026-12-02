#!/bin/sh
# 決定ログから、ポリシーの判定を 1 行ずつ出す（時刻は UTC）。
#   sh scripts/decisions.sh               # greenlight 箱の全部
#   sh scripts/decisions.sh mcp           # MCP の呼び出しだけ
#   BOX=handwritten sh scripts/decisions.sh mcp
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
log="$here/.state/${BOX:-greenlight}/private/telemetry/records.jsonl"
filter=${1:-}
jq -r --arg f "$filter" '
  .resourceLogs[]?.scopeLogs[]? | select(.scope.name == "strands-box.policy") | .logRecords[]
  | ([.attributes[] | {(.key): (.value | to_entries[0].value)}] | add) as $a
  | select($f == "" or ($a["strands.box.policy.category"] == $f))
  | [ (.timeUnixNano | tonumber / 1e9 | strftime("%H:%M:%SZ")),
      $a["strands.box.policy.verdict"],
      $a["strands.box.policy.action"],
      ($a["strands.box.policy.rule"] // "-"),
      ($a["strands.box.policy.resource"] // ""),
      ($a["strands.box.policy.reason"] // "") ] | @tsv' "$log"

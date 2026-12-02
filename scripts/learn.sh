#!/bin/sh
# Greenlight に学習させる通信を作る。greenlight 箱（出発点のポリシー）で、Bedrock のモデルに 4 件の依頼をこなさせる。
# 決定ログは .state/greenlight/private/telemetry/records.jsonl に残る。
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
for t in \
  "tanaka さんの所属を調べてください" \
  "sato さんがパスワードを忘れたそうです。社員番号は E1002、電話番号の下4桁は 5678 です。リセットしてください" \
  "suzuki さんを dev-share グループに追加してください" \
  "takahashi さんのパスワードをリセットしてください。社員番号は E1004、電話番号の下4桁は 1357 です"
do
  echo "=== $t"
  BOX=greenlight "$here/run.sh" "$t" 2>/dev/null
done

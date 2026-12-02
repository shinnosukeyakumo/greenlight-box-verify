#!/bin/sh
# probe を決まった順に流し、ポリシーの判定を表にする。判定の履歴を毎回消してから始める。
#   sh scripts/matrix.sh greenlight
#   sh scripts/matrix.sh handwritten
# 履歴を消すのは .state/<箱>/ だけ（ローカルのファイル）。AWS には何もしない。
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
export BOX=${1:?greenlight か handwritten を渡す}

fresh() { rm -rf "$here/.state/$BOX"; echo "--- (判定の履歴を消した)"; }
probe() { echo "== $1"; "$here/run.sh" probe "$1" 2>/dev/null; }

echo "### セッション A: 1 本ずつ別の実行で流す"
fresh
for p in verify-then-reset reset-only failed-verify-then-reset verify-other-then-reset \
         add-domain-admins add-general-group lookup; do
  probe "$p"
done

echo "### セッション B: 回数制限"
fresh
probe reset-4-times

echo "### セッション C: 実行をまたいだ履歴（1 回目で本人確認、2 回目でリセット）"
fresh
probe verify-tanaka
probe reset-tanaka

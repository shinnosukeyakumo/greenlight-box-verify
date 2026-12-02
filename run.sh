#!/bin/sh
# Box の中でエージェントを動かす。引数はそのままエージェントに渡る。
#   ./run.sh "tanaka さんの所属を調べて"            # greenlight 箱（既定）
#   BOX=handwritten ./run.sh probe reset-only       # 手書きポリシーの箱
here=$(cd "$(dirname "$0")" && pwd)
box=${BOX:-greenlight}
AWS_CONFIG_FILE="$here/aws/config" exec "$here/box-core/box" run --config "$here/box-$box.toml" -- "$@"

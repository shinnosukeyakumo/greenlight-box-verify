#!/bin/sh
# 検証環境を作る。
#   1. Box Core（版を固定）を ./box-core に取得する
#   2. Homebrew の Python 3.14 で runtime/.venv を作り、依存を入れる
#   3. MCP サーバーの起動スクリプト bin/helpdesk-mcp を作る
#   4. Bedrock 署名用の AWS 設定 aws/config を作る
#   5. box.toml.in から box-greenlight.toml と box-handwritten.toml を作る
set -eu

here=$(cd "$(dirname "$0")" && pwd)
cd "$here"

BOX_VERSION=${BOX_VERSION:-v0.3.3}
python=${PYTHON:-/opt/homebrew/bin/python3.14}
[ -x "$python" ] || { echo "no Python at $python: run 'brew install python@3.14'" >&2; exit 1; }

if [ ! -x box-core/box ]; then
  curl -fsSL https://raw.githubusercontent.com/strands-agents/box/refs/heads/main/download.sh | BOX_VERSION="$BOX_VERSION" sh
fi
./box-core/box --version

if [ ! -x runtime/.venv/bin/python3 ]; then
  "$python" -m venv runtime/.venv
fi
runtime/.venv/bin/python3 -m pip install --quiet --upgrade pip
runtime/.venv/bin/python3 -m pip install --quiet -r requirements.txt

mkdir -p bin tmp work
cat > bin/helpdesk-mcp <<EOF
#!$here/runtime/.venv/bin/python3
import runpy
runpy.run_path("$here/helpdesk/server.py", run_name="__main__")
EOF
chmod +x bin/helpdesk-mcp

# Python とその拡張モジュールがリンクしている Homebrew の keg（openssl@3 か @4 かは環境で違う）を
# 洗い出し、サンドボックスの read に入れる。
base=$(runtime/.venv/bin/python3 -c 'import sys; print(sys.base_prefix)')
reads=$( { echo /opt/homebrew/opt/python@3.14; otool -L "$base"/lib/python3.*/lib-dynload/*.so | grep -o '/opt/homebrew/opt/[^/ ]*'; } \
  | sort -u | while read -r opt; do printf '  "%s",\\n' "$(cd "$opt" && pwd -P)"; done )

# Box は AWS SSO や `aws login` のプロファイルを読めない。そこで AWS CLI に一時的な鍵を出させる
# credential_process のプロファイルを、このリポ専用の設定ファイルに作る（~/.aws は変更しない）。
SOURCE_PROFILE=${SOURCE_PROFILE:-default}
aws_cli=$(command -v aws) || { echo "aws CLI not found" >&2; exit 1; }
mkdir -p aws
cat > aws/config <<EOF
[profile box-bedrock]
credential_process = env AWS_CONFIG_FILE=$HOME/.aws/config $aws_cli configure export-credentials --profile $SOURCE_PROFILE --format process
EOF

# Box は box_dir を自分で 0700 で作る。親の .state だけ用意する。
mkdir -p .state && chmod 700 .state
for name in greenlight handwritten; do
  sed -e "s|@ROOT@|$here|g" -e "s|@NAME@|$name|g" -e "s|@BREW_READS@|$reads|" box.toml.in > "box-$name.toml"
  echo "wrote $here/box-$name.toml"
done

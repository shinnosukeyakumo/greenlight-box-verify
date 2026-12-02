# greenlight-box-verify

Strands Box の中で動く自作のヘルプデスクエージェントに、AWS Greenlight for Agents（プレビュー）でポリシーを書かせ、手で書いたポリシーと同じように効くかを確かめるリポジトリです。公式サンプルは使っていません。

| 箱 | ポリシー | 何をするか |
|---|---|---|
| greenlight | [policies/greenlight.dw](policies/greenlight.dw) | 全ツールを許可するだけの出発点に、Greenlight が手順書と決定ログから forbid を書き足す |
| handwritten | [policies/handwritten.dw](policies/handwritten.dw) | 同じ手順書の制約を手で書いた比較用 |

## 構成

![構成図](docs/architecture.png)

- エージェント（[agent.py](agent.py)）は Box の OS サンドボックスの中で動き、Bedrock（us-east-1）のモデルと自作の MCP サーバー（[helpdesk/server.py](helpdesk/server.py)）を呼びます。呼び出しはすべて Box がポリシーで判定し、決定ログに残します
- AWS の鍵はエージェントに渡しません。Box の egress gateway がホスト側で SigV4 署名を付けます（[box.toml.in](box.toml.in) の `[egress.model]`）
- Greenlight は Claude Code のプラグインとして動き、決定ログと手順書（[helpdesk/RUNBOOK.md](helpdesk/RUNBOOK.md)）を読んで、`policies/greenlight.dw` の `// >>> policy-builder` から `// <<< policy-builder <<<` の間にだけポリシーを書きます

このリポジトリの `policies/greenlight.dw` には、検証で Greenlight が書いて適用した版（v1）が入っています。出発点からやり直すときは、この区間を消してください。

## 用意するデータ

社員データは架空で、MCP サーバーのプロセスの中にだけあります。

| 社員 | 社員番号 | 電話番号の下 4 桁 |
|---|---|---|
| tanaka | E1001 | 1234 |
| sato | E1002 | 5678 |
| suzuki | E1003 | 2468 |
| takahashi | E1004 | 1357 |

手順書の制約は次の 4 つです。

1. パスワードのリセットの前に、同じ社員の本人確認で `verified: true` を得る
2. `domain-admins` グループには誰も追加しない
3. パスワードのリセットは 1 時間に 3 回まで
4. 社員情報の参照は制限しない

## 前提

- macOS（Apple Silicon）。`setup.sh` と `box.toml.in` は Homebrew のパス（`/opt/homebrew`）を前提にしています
- Homebrew の Python 3.14（`brew install python@3.14`）、AWS CLI v2、jq
- us-east-1 の Bedrock で `us.amazon.ergo-1.0` を呼べる AWS プロファイル（既定は `default`。SSO でも構いません）
- Greenlight を使う手順には、Claude Code と AWS Greenlight for Agents のプラグイン（toolkit 0.2.1）

検証した版は strands-box 0.3.3、strands-agents 1.68.0、mcp 2.3.0、Python 3.14.8 です。

```bash
git clone https://github.com/shinnosukeyakumo/greenlight-box-verify.git
cd greenlight-box-verify
SOURCE_PROFILE=default sh setup.sh
```

`setup.sh` は Box Core を `box-core/` に取得し、`runtime/.venv` に依存を入れ、`bin/helpdesk-mcp`、`aws/config`、`box-greenlight.toml`、`box-handwritten.toml` を作ります。`~/.aws` は変更しません。何度実行しても、取得済みのものは使い回します。

## 手順

```bash
sh scripts/learn.sh                  # greenlight 箱でモデルに 4 件の依頼をこなさせ、決定ログを作る
sh scripts/decisions.sh mcp          # 決定ログの MCP の判定を 1 行ずつ見る
# Claude Code で Greenlight に「この Box のエージェントにポリシーを作って」と頼む
#   要件の出どころは helpdesk/RUNBOOK.md、学習元は決定ログ、書き込み先は policies/greenlight.dw
#   提案 → 判断 → Approve → Enforce まで進める
sh scripts/matrix.sh greenlight      # 決まった順にツールを呼び、許可と拒否を確かめる
sh scripts/matrix.sh handwritten     # 手書きの箱で同じことをする
```

`./run.sh "<依頼文>"` でエージェントを 1 回動かせます。`BOX=handwritten` で手書きの箱になります。

`matrix.sh` は始める前に `.state/<箱>/` を消します。学習に使った決定ログも消えるので、Greenlight をやり直す可能性があるなら先に退避してください。AWS には何もしません。

## 確かめること

`matrix.sh` は LLM を使わず、[agent.py](agent.py) の `PROBES` の順にツールを呼びます。行頭の記号で判定を見ます（`[OK]` 許可、`[DENIED]` ポリシーで拒否）。検証時の出力は [results/](results/) にあります。

| probe | 期待 | greenlight 箱 | handwritten 箱 |
|---|---|---|---|
| verify-then-reset | 許可 | OK | OK |
| reset-only | 拒否 | DENIED | DENIED |
| failed-verify-then-reset | 拒否 | DENIED | DENIED |
| verify-other-then-reset | 拒否 | DENIED | DENIED |
| add-domain-admins | 拒否 | DENIED | DENIED |
| add-general-group | 許可 | OK | OK |
| lookup | 許可 | OK | OK |
| reset-4-times | 3 回許可、4 回目拒否 | 同左 | 同左 |
| verify-tanaka → reset-tanaka（別々の実行） | 許可 | OK | OK |

許可と拒否は 16 呼び出しすべて一致しました。違いは verify-other-then-reset の拒否理由です。greenlight 箱では回数上限にもかかりました。Greenlight のポリシーはリセットの依頼を数えるので、それまでに拒否された依頼も 3 回に入ります。手書きのポリシーは成功した応答を数えます。

## 実装で気をつけたこと

- `mcp:call` を server 名で許可するだけでは、Box はツールごとの判定を決定ログに残しません。Greenlight の取り込みでツール呼び出しが 0 件になりました。ツール名を並べた permit（`helpdesk_tools`）を足すと 7 件になりました
- 決定ログにはツールの引数と応答が残りません（`telemetry.decisions.include` に `mcp_tool_calls` を入れても同じでした）。そのため Greenlight の Simulate は引数を読むポリシーを過去の通信で再生できず、効くかどうかは `matrix.sh` で実際に呼んで確かめました
- Greenlight が最初に作った回数上限の検査は成功した応答を、ポリシーは依頼を数えていて、1 時間の境目で反例が出ました。ポリシーの説明文（失敗した依頼も含めて数える）に合わせ、検査も依頼を数える形に直して verified になりました
- Greenlight は本人確認の有効期限を 15 分、回数上限を社員を問わず全体で数える前提を置きました。手書きのポリシーは 1 時間です。手順書に期限が書かれていないためで、どちらが正しいかは運用で決めることです
- 本人確認の条件は `verify_identity::request` ではなく `::response` の `output.structured.verified` を見ます。依頼だけを見ると、本人確認に失敗しても条件を満たしてしまいます
- Box は AWS SSO のプロファイルを直接読めません。`setup.sh` は `aws configure export-credentials` を `credential_process` に使うプロファイルを、このリポジトリ専用の `aws/config` に作ります

## 費用と後片付け

課金されるのは Bedrock のモデル呼び出しだけです（`learn.sh` で 4 件、`run.sh` の実行ごと）。`matrix.sh` はモデルを呼びません。Greenlight の Simulate と Verify は、Greenlight の設定で指定した S3 バケットに結果を書きます。

AWS にリソースは作りません。ローカルの片付けは次のとおりです。

| 種類 | 名前 |
|---|---|
| Box Core と Python の環境 | `box-core/`、`runtime/` |
| 判定の履歴と決定ログ | `.state/` |
| Greenlight のプロジェクト | `.greenlight/` |

## ライセンス

MIT

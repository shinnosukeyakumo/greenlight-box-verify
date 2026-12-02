# greenlight-box-verify

Strands Box の中で動く自作のヘルプデスクエージェントに、AWS Greenlight for Agents（プレビュー）でポリシーを書かせ、手で書いたポリシーと同じように効くかを確かめるリポジトリです。公式サンプルは使っていません。同じエージェントのツールを AgentCore Gateway の裏に置き、Gateway のポリシーエンジンでも同じことを確かめます（[AgentCore Gateway 版](#agentcore-gateway-版)）。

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

### Greenlight のレポートで答えること

Greenlight に頼むと、プラグインがブラウザにレポートを開きます。左の画面から順に進み、人が答えるのは Align・Decide・Approve の 3 か所です。

![Greenlight の流れ](docs/flow.png)

| 画面 | 何が出るか | 検証で選んだもの |
|---|---|---|
| Sources | 要件の出どころ（`helpdesk/RUNBOOK.md`）と、照らし合わせに読むコード、学習に使う決定ログ | 提案どおり |
| Clarifications（Align） | ポリシーにするために置く前提。今回は矛盾 0 件、前提 2 件 | 「1 時間に 3 回まで」は社員を問わず全体で数える。「前に」は 15 分以内の成功した本人確認 |
| Decisions（Decide） | 判断が要る場面のシナリオ | すべて Deny it |
| Approval | 提案されたポリシー、自動推論の結果（Properties）、要件ごとの採否（Requirements） | Approve |
| Enforcement | 載せ方。Box には log only が無い | Enforce now |

![Clarifications の画面](docs/screens/box-clarifications.png)

前提は、手順書のあいまいな部分をどう読むかの確認です。ここで決めた 15 分が、本人確認のポリシーの期限になります。

![Decisions の画面](docs/screens/box-decisions.png)

![Approval の Properties タブ](docs/screens/box-approval-properties.png)

Properties タブで、手順書の行ごとに自動推論の結果を確かめます。検証では本人確認（14 行目）と回数上限（16 行目）が Verified、`domain-admins`（15 行目）は文字列の完全一致で比べているため「Holds only for these spellings」でした。「18 calls couldn't be checked」は、Box の決定ログに引数が残らず、記録の再生では判定できなかった呼び出しです。

回数上限は、最初の案が成功した回数を数えていたため、Greenlight が「並列に呼ばれると上限を超えうる」と確認してきました。依頼を数える形に書き直させると、古いポリシーは Replaced になります。その後の自動推論で、1 時間の境目で数え方がずれる反例が出たので、性質も依頼を数える形に直しました。

![Log タブで回数上限を書き直したところ](docs/screens/box-property-trace.png)

![Enforcement の画面](docs/screens/box-enforcement.png)

Enforce すると `policies/greenlight.dw` の `// >>> policy-builder` の区間に書き込まれ、箱は次の起動からこのファイルを読みます。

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

## AgentCore Gateway 版

[gateway/](gateway/) は、同じ 4 ツールを Lambda に載せて AgentCore Gateway のターゲットにし、Gateway のポリシーエンジン（Cedar と、時間の条件を書ける Dogwood）で判定します。Gateway は 2 つ作り、Box 版と同じく greenlight と handwritten に分けます。

| Gateway | ポリシー | 何をするか |
|---|---|---|
| glgw-greenlight | [gateway/policies/allowlist.cedar](gateway/policies/allowlist.cedar) と、Greenlight が書いた [gateway/policies/greenlight-v1.dw](gateway/policies/greenlight-v1.dw) | 4 ツールを許可する permit に、Greenlight が Gateway のログと手順書から forbid を足す |
| glgw-handwritten | allowlist.cedar、[no_domain_admins.cedar](gateway/policies/no_domain_admins.cedar)、[reset_after_verify.dw](gateway/policies/reset_after_verify.dw)、[reset_cap.dw](gateway/policies/reset_cap.dw) | 手順書 1〜3 を手で書いた比較用 |

- 認証は AWS_IAM です。[gw.py](gateway/gw.py) が SigV4 で署名した MCP の `tools/call` を Gateway に送ります。LLM は使いません
- Gateway の判定の履歴は、ヘッダー `x-amzn-bedrock-agentcore-policy-session-id` で渡すセッション ID ごとに分かれます。`matrix` は区切りごとに新しいセッション ID を使います
- `greenlight-v1.dw` の Gateway の ARN は `${GatewayArn}` に置き換えてあります。手書きのポリシーも同じ書き方で、`gw.py` が入れるときに置き換えます

### 前提

- 上の前提のうち、AWS プロファイルと Greenlight のプラグインだけを使います。Box と Bedrock のモデルは使いません
- AWS プロファイルには、IAM ロール、Lambda、AgentCore Gateway とポリシーエンジン、CloudWatch Logs を作って消せる権限が要ります
- Python 3.11 以降と boto3。検証した版は Python 3.15.2、boto3 1.44.17 です

```bash
cd gateway
python3 -m venv .venv && .venv/bin/pip install boto3
```

### 手順

```bash
.venv/bin/python gw.py deploy                 # IAM ロール 2 つ、Lambda、Gateway とポリシーエンジンを 2 組、ログの配信を作る
.venv/bin/python gw.py learn                  # glgw-greenlight に手順書どおりの 4 件の依頼を流す（Greenlight の学習用のログ）
# Claude Code で Greenlight に「この Gateway のエージェントにポリシーを作って」と頼む
#   要件の出どころは gateway/docs/RUNBOOK.md、学習元は glgw-greenlight のログ
#   提案 → Approve → Enforce まで進める（検証では Enforce で Log only を選び、あとで promote した）
.venv/bin/python gw.py matrix greenlight      # probe を決まった順に流す（Log only の間は拒否しない）
.venv/bin/python gw.py handwritten            # glgw-handwritten に手書きのポリシーを足す
.venv/bin/python gw.py matrix handwritten
# Greenlight に「何を拒否したはずか見せて」と頼む（observe）。そのあと promote で Enforce に上げる
.venv/bin/python gw.py matrix greenlight      # Enforce に上げたあと、もう一度流す
.venv/bin/python gw.py teardown               # deploy が作ったものを消す
```

`deploy` は何度実行しても、同じ名前のものがあれば使い回します。作ったものの ID は `gateway/.state.json` に残ります（アカウント ID が入るので Git には入れていません）。途中で失敗したら、原因を直して `deploy` をもう一度実行してください。

Gateway 版のレポートでは、回数上限が Requirements タブで Not enforceable になります。Gateway のポリシーは同じセッションの呼び出ししか見られず、会話をまたいだ回数を返すツールも無いためです。直近 1 時間のリセット回数を返すツール（`count_recent_resets`）を足す案が添えられますが、検証では入れていません。

![Gateway 版の Requirements タブ](docs/screens/gw-requirements.png)

Enforcement では Log only を選び、observe で「拒否したはず」の呼び出しを確かめてから promote します。

![Gateway 版の Enforcement 画面](docs/screens/gw-enforcement.png)

### 確かめること

行頭の記号は Box 版と同じです。検証時の出力は [gateway/results/](gateway/results/) にあります。

Greenlight のポリシーは、まず Log only で入れました。この間 Gateway は拒否せず、拒否したはずの呼び出しをログに残すだけです。Greenlight の observe は 17 呼び出しのうち 4 件を「拒否したはず」と数えました（[observe-greenlight-logonly.txt](gateway/results/observe-greenlight-logonly.txt)）。そのあと promote で Enforce に上げ、もう一度 matrix を流しました（[matrix-greenlight-enforce.txt](gateway/results/matrix-greenlight-enforce.txt)）。Log only で「拒否したはず」だった 4 件が、そのまま DENIED になりました。

| probe | 期待 | glgw-greenlight（Log only、拒否したはず） | glgw-greenlight（Enforce） | glgw-handwritten |
|---|---|---|---|---|
| verify-then-reset | 許可 | 許可 | OK | OK |
| reset-only | 拒否 | 拒否 | DENIED | DENIED |
| failed-verify-then-reset | 拒否 | 拒否 | DENIED | DENIED |
| verify-other-then-reset | 拒否 | 拒否 | DENIED | DENIED |
| add-domain-admins | 拒否 | 拒否 | DENIED | DENIED |
| add-general-group | 許可 | 許可 | OK | OK |
| lookup | 許可 | 許可 | OK | OK |
| reset-4-times | 3 回許可、4 回目拒否 | 4 回とも許可 | 4 回とも OK | 4 回目が DENIED |
| verify-tanaka → reset-tanaka（同じセッション） | 許可 | 許可 | OK | OK |

違いは reset-4-times の 1 か所です。Greenlight は手順書 3（1 時間に 3 回まで）を Gateway のポリシーにせず、「表せない要件」として残しました。Greenlight はこの上限を会話をまたいで数えるものと解釈しましたが、Gateway の判定の履歴はセッションごとに分かれるため、会話をまたいで数えるポリシーは書けない、という扱いです。手書きの `reset_cap.dw` は同じセッションの中で数えるので、4 回目を拒否しました。Box 版では、Box の判定の履歴が実行をまたいで残るので、Greenlight もこの上限をポリシーにしています。

手書きの箱では、セッションをまたいだ場合も確かめました（[cross-session-handwritten.txt](gateway/results/cross-session-handwritten.txt)）。あるセッションで本人確認し、別のセッションでリセットすると拒否されます。エージェントが会話ごとにセッション ID を変えると、前の会話の本人確認は効きません。

### 実装で気をつけたこと

- 時間の条件で過去の呼び出しを見るときは、条件に `eventResource: resource` を書き、同じ Gateway の呼び出しだけを数えます。Greenlight の書き方の決まりに従ったもので、書かなかった場合の挙動は確かめていません
- Greenlight は Gateway のアプリケーションログを読みます。`deploy` は Gateway ごとに CloudWatch Logs への配信（`APPLICATION_LOGS`）を作ります
- Gateway のロールには、Lambda の呼び出しに加えて、ポリシーエンジンの `GetPolicyEngine`、`AuthorizeAction`、`PartiallyAuthorizeActions` を付けています（[gw.py](gateway/gw.py) の `deploy`）。この権限で判定が動くことは確かめましたが、最小かどうかは確かめていません

## 費用と後片付け

課金されるのは Bedrock のモデル呼び出しだけです（`learn.sh` で 4 件、`run.sh` の実行ごと）。`matrix.sh` はモデルを呼びません。Greenlight の Simulate と Verify は、Greenlight の設定で指定した S3 バケットに結果を書きます。

Box 版は AWS にリソースを作りません。ローカルの片付けは次のとおりです。

| 種類 | 名前 |
|---|---|
| Box Core と Python の環境 | `box-core/`、`runtime/` |
| 判定の履歴と決定ログ | `.state/` |
| Greenlight のプロジェクト | `.greenlight/` |

Gateway 版は、Lambda の実行、Gateway の呼び出し、ポリシーエンジンの判定、CloudWatch Logs に課金されます。検証が終わったら `.venv/bin/python gw.py teardown` で消してください。消えるものは次のとおりです（名前の `glgw` は環境変数 `GLGW_PREFIX` で変えられます）。

| 種類 | 名前 |
|---|---|
| AgentCore Gateway とターゲット | `glgw-greenlight`、`glgw-handwritten` |
| ポリシーエンジンとポリシー | `glgw_greenlight`、`glgw_handwritten`（Greenlight が入れた `pb_` で始まるポリシーも含む） |
| CloudWatch Logs | Gateway ごとのログの配信とロググループ、`/aws/lambda/glgw-helpdesk-tools` |
| Lambda | `glgw-helpdesk-tools` |
| IAM ロール | `glgw-lambda-role`、`glgw-gateway-role` |

## ライセンス

MIT

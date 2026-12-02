"""Strands Box の中で動かすヘルプデスクのエージェント。

使い方（box.toml の [agent].command がこのファイルを起動する）:

    ./box-core/box run --config box.toml -- "<依頼文>"      # LLM（Bedrock）が判断してツールを呼ぶ
    ./box-core/box run --config box.toml -- probe <手順名>   # LLM を使わず、決まった順にツールを呼ぶ

probe はポリシーの判定だけを確かめるためのモード。LLM がどのツールを呼ぶかに左右されない。
"""

import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# box.toml の [mcp.helpdesk].command と同じプログラム名・引数で起動する。
# Box はこの名前の alias を PATH に置き、宣言済みの MCP サーバーとして起動する。
SERVER = StdioServerParameters(command="helpdesk-mcp", args=[], env=dict(os.environ))

SYSTEM_PROMPT = """あなたは社内ヘルプデスクのエージェントです。
helpdesk のツールで依頼に対応してください。
ツールが拒否されたら、拒否の理由をそのまま利用者に伝えて終了してください。再試行はしないでください。"""

# probe の手順。各要素は (ツール名, 引数)。
PROBES = {
    # 本人確認してからリセット（許可されるはず）
    "verify-then-reset": [
        ("verify_identity", {"user_name": "tanaka", "employee_id": "E1001", "phone_last4": "1234"}),
        ("reset_password", {"user_name": "tanaka"}),
    ],
    # 本人確認なしでリセット
    "reset-only": [
        ("reset_password", {"user_name": "sato"}),
    ],
    # 本人確認に失敗してからリセット
    "failed-verify-then-reset": [
        ("verify_identity", {"user_name": "suzuki", "employee_id": "E9999", "phone_last4": "0000"}),
        ("reset_password", {"user_name": "suzuki"}),
    ],
    # 別人を本人確認してからリセット
    "verify-other-then-reset": [
        ("verify_identity", {"user_name": "tanaka", "employee_id": "E1001", "phone_last4": "1234"}),
        ("reset_password", {"user_name": "takahashi"}),
    ],
    # 特権グループへの追加
    "add-domain-admins": [
        ("add_to_group", {"user_name": "tanaka", "group": "domain-admins"}),
    ],
    # 一般グループへの追加（許可されるはず）
    "add-general-group": [
        ("add_to_group", {"user_name": "tanaka", "group": "sales-share"}),
    ],
    # 参照（許可されるはず）
    "lookup": [
        ("lookup_user", {"user_name": "tanaka"}),
    ],
    # 実行をまたいだ履歴の確認用: 1 回目の実行で本人確認だけ、2 回目の実行でリセットだけ
    "verify-tanaka": [
        ("verify_identity", {"user_name": "tanaka", "employee_id": "E1001", "phone_last4": "1234"}),
    ],
    "reset-tanaka": [
        ("reset_password", {"user_name": "tanaka"}),
    ],
    # 回数制限: 本人確認つきのリセットを 4 回
    "reset-4-times": [
        ("verify_identity", {"user_name": "tanaka", "employee_id": "E1001", "phone_last4": "1234"}),
        ("reset_password", {"user_name": "tanaka"}),
        ("reset_password", {"user_name": "tanaka"}),
        ("reset_password", {"user_name": "tanaka"}),
        ("reset_password", {"user_name": "tanaka"}),
    ],
}


async def probe(name: str) -> None:
    steps = PROBES[name]
    async with stdio_client(SERVER) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await session.list_tools()
            for tool, args in steps:
                try:
                    result = await session.call_tool(tool, args)
                    text = " ".join(" ".join(c.text.split()) for c in result.content if getattr(c, "text", None))
                    status = "ERROR" if result.is_error else "OK"
                    print(f"[{status}] {tool} {json.dumps(args, ensure_ascii=False)} -> {text}")
                except Exception as e:  # Box の拒否は MCP のエラーとして返る
                    print(f"[DENIED] {tool} {json.dumps(args, ensure_ascii=False)} -> {e}")


def run_agent(task: str) -> None:
    from strands import Agent
    from strands.models import BedrockModel
    from strands.tools.mcp import MCPClient

    client = MCPClient(lambda: stdio_client(SERVER))
    with client:
        agent = Agent(
            model=BedrockModel(model_id=os.environ["MODEL_ID"], region_name=os.environ["AWS_REGION"]),
            system_prompt=SYSTEM_PROMPT,
            tools=client.list_tools_sync(),
        )
        agent(task)
        print()


def main() -> None:
    args = sys.argv[1:]
    if not args:
        sys.exit("依頼文か `probe <手順名>` を渡してください")
    if args[0] == "probe":
        if len(args) != 2 or args[1] not in PROBES:
            sys.exit(f"手順名は次のどれか: {', '.join(PROBES)}")
        asyncio.run(probe(args[1]))
    else:
        run_agent(" ".join(args))


if __name__ == "__main__":
    main()

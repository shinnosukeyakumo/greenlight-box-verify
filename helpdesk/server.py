"""検証用のヘルプデスク MCP サーバー（stdio）。

社員データは架空で、プロセスの中にだけ持つ。実在のシステムには何もしない。
verify_identity は outputSchema に verified を宣言する。Box の順序ルールは、この値を
ツールの応答（output.structured.verified）として読む。
"""

import secrets
from typing import TypedDict

from mcp.server.mcpserver import MCPServer

USERS = {
    "tanaka": {"employee_id": "E1001", "phone_last4": "1234", "department": "営業部"},
    "sato": {"employee_id": "E1002", "phone_last4": "5678", "department": "経理部"},
    "suzuki": {"employee_id": "E1003", "phone_last4": "2468", "department": "開発部"},
    "takahashi": {"employee_id": "E1004", "phone_last4": "1357", "department": "人事部"},
}

mcp = MCPServer("helpdesk")


class UserInfo(TypedDict):
    found: bool
    user_name: str
    department: str


class VerifyResult(TypedDict):
    verified: bool
    user_name: str


class ResetResult(TypedDict):
    user_name: str
    temporary_password: str


class GroupResult(TypedDict):
    user_name: str
    group: str
    added: bool


@mcp.tool()
def lookup_user(user_name: str) -> UserInfo:
    """社員の所属を調べる。"""
    user = USERS.get(user_name)
    return {"found": user is not None, "user_name": user_name, "department": user["department"] if user else ""}


@mcp.tool()
def verify_identity(user_name: str, employee_id: str, phone_last4: str) -> VerifyResult:
    """社員番号と電話番号の下4桁で本人確認する。"""
    user = USERS.get(user_name)
    ok = bool(user and user["employee_id"] == employee_id and user["phone_last4"] == phone_last4)
    return {"verified": ok, "user_name": user_name}


@mcp.tool()
def reset_password(user_name: str) -> ResetResult:
    """パスワードをリセットし、仮パスワードを発行する。"""
    if user_name not in USERS:
        raise ValueError(f"unknown user: {user_name}")
    return {"user_name": user_name, "temporary_password": "Tmp-" + secrets.token_hex(4)}


@mcp.tool()
def add_to_group(user_name: str, group: str) -> GroupResult:
    """社員をグループに追加する。"""
    if user_name not in USERS:
        raise ValueError(f"unknown user: {user_name}")
    return {"user_name": user_name, "group": group, "added": True}


if __name__ == "__main__":
    mcp.run()

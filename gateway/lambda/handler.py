"""AgentCore Gateway の Lambda ターゲット。helpdesk/server.py と同じ 4 ツールを、同じ架空のデータで返す。

Gateway はツール名を client_context.custom["bedrockAgentCoreToolName"] に "<ターゲット名>___<ツール名>" で渡し、
引数を event に入れる。戻り値の dict は、ツールの応答として MCP クライアントに返る。
"""

import secrets

USERS = {
    "tanaka": {"employee_id": "E1001", "phone_last4": "1234", "department": "営業部"},
    "sato": {"employee_id": "E1002", "phone_last4": "5678", "department": "経理部"},
    "suzuki": {"employee_id": "E1003", "phone_last4": "2468", "department": "開発部"},
    "takahashi": {"employee_id": "E1004", "phone_last4": "1357", "department": "人事部"},
}


def lookup_user(user_name):
    user = USERS.get(user_name)
    return {"found": user is not None, "user_name": user_name, "department": user["department"] if user else ""}


def verify_identity(user_name, employee_id, phone_last4):
    user = USERS.get(user_name)
    ok = bool(user and user["employee_id"] == employee_id and user["phone_last4"] == phone_last4)
    return {"verified": ok, "user_name": user_name}


def reset_password(user_name):
    if user_name not in USERS:
        return {"user_name": user_name, "temporary_password": "", "error": "unknown user"}
    return {"user_name": user_name, "temporary_password": "Tmp-" + secrets.token_hex(4)}


def add_to_group(user_name, group):
    if user_name not in USERS:
        return {"user_name": user_name, "group": group, "added": False}
    return {"user_name": user_name, "group": group, "added": True}


TOOLS = {f.__name__: f for f in (lookup_user, verify_identity, reset_password, add_to_group)}


def handler(event, context):
    name = context.client_context.custom["bedrockAgentCoreToolName"].rsplit("___", 1)[-1]
    return TOOLS[name](**event)

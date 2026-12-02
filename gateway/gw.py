"""AgentCore Gateway 版の検証を作る・動かす・消す。

    python gw.py deploy            # Lambda、Gateway 2 つ、ポリシーエンジン 2 つ、ログの配信を作る
    python gw.py learn             # greenlight の Gateway に、手順書どおりの 4 件の依頼を流す（学習用のログ）
    python gw.py probe <箱> <手順名> [セッション ID]
    python gw.py matrix <箱>       # probe を決まった順に流し、許可と拒否を表にする
    python gw.py handwritten       # handwritten の Gateway に手書きのポリシー 2 本を足す
    python gw.py teardown          # deploy が作ったものを AWS から消す

<箱> は greenlight か handwritten。AWS のプロファイルは AWS_PROFILE（既定 default）、リージョンは us-east-1。
作ったものの ID は .state.json に残す（アカウント ID が入るので Git には入れない）。
"""

import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from urllib.parse import urlparse

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import ClientError

HERE = os.path.dirname(os.path.abspath(__file__))


def _probes():
    """Box 版の agent.py から PROBES だけを読む（agent.py の依存 mcp を入れずに済むように）。"""
    import ast
    tree = ast.parse(open(os.path.join(os.path.dirname(HERE), "agent.py")).read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PROBES":
            return ast.literal_eval(node.value)
    raise RuntimeError("PROBES not found in agent.py")


PROBES = _probes()  # Box 版と同じ手順を使う

REGION = "us-east-1"
PREFIX = os.environ.get("GLGW_PREFIX", "glgw")
BOXES = ("greenlight", "handwritten")
TARGET = "helpdesk"  # ツールは helpdesk___<ツール名> として見える
LAMBDA_NAME = f"{PREFIX}-helpdesk-tools"
LAMBDA_ROLE = f"{PREFIX}-lambda-role"
GATEWAY_ROLE = f"{PREFIX}-gateway-role"
STATE = os.path.join(HERE, ".state.json")
SESSION_HEADER = "x-amzn-bedrock-agentcore-policy-session-id"

session = boto3.Session(profile_name=os.environ.get("AWS_PROFILE", "default"), region_name=REGION)


def client(name):
    return session.client(name)


def gateway_name(box):
    return f"{PREFIX}-{box}"


def engine_name(box):
    return f"{PREFIX}_{box}"


def log_group(box):
    return f"/aws/vendedlogs/bedrock-agentcore/gateway/APPLICATION_LOGS/{gateway_name(box)}"


def load():
    return json.load(open(STATE)) if os.path.exists(STATE) else {}


def save(**kw):
    s = load()
    s.update(kw)
    json.dump(s, open(STATE, "w"), indent=2)
    return s


def step(msg):
    print(f"  - {msg}", flush=True)


def wait(fetch, done, label, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        r = fetch()
        if done(r):
            return r
        time.sleep(3)
    sys.exit(f"timed out waiting for {label}")


def ignore(code, fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except ClientError as e:
        if e.response["Error"]["Code"] not in (code if isinstance(code, tuple) else (code,)):
            raise


# ---------------------------------------------------------------- deploy


def put_role(name, service, statements):
    iam = client("iam")
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        step(f"created role {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName="inline", PolicyDocument=json.dumps({"Version": "2012-10-17", "Statement": statements}))
    return arn


def deploy_lambda(role_arn):
    lam = client("lambda")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(os.path.join(HERE, "lambda", "handler.py"), "handler.py")
    code = buf.getvalue()
    try:
        arn = lam.get_function(FunctionName=LAMBDA_NAME)["Configuration"]["FunctionArn"]
        lam.update_function_code(FunctionName=LAMBDA_NAME, ZipFile=code)
        step(f"updated lambda {LAMBDA_NAME}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        for _ in range(10):  # 作ったばかりのロールは Lambda から見えるまで少しかかる
            try:
                arn = lam.create_function(FunctionName=LAMBDA_NAME, Runtime="python3.13", Role=role_arn,
                                          Handler="handler.handler", Code={"ZipFile": code}, Timeout=10)["FunctionArn"]
                break
            except ClientError as e2:
                if e2.response["Error"]["Code"] != "InvalidParameterValueException":
                    raise
                time.sleep(5)
        step(f"created lambda {LAMBDA_NAME}")
    wait(lambda: lam.get_function(FunctionName=LAMBDA_NAME)["Configuration"],
         lambda c: c["State"] == "Active" and c.get("LastUpdateStatus") in (None, "Successful"), "lambda")
    return arn


def ensure_engine(ctl, box):
    found = [e for e in ctl.list_policy_engines()["policyEngines"] if e["name"] == engine_name(box)]
    if found:
        return found[0]["policyEngineId"], found[0]["policyEngineArn"]
    eid = ctl.create_policy_engine(name=engine_name(box))["policyEngineId"]
    e = wait(lambda: ctl.get_policy_engine(policyEngineId=eid), lambda r: r["status"] in ("ACTIVE", "CREATE_FAILED", "FAILED"), "engine")
    if e["status"] != "ACTIVE":
        sys.exit(f"engine failed: {e.get('statusReasons')}")
    step(f"created policy engine {engine_name(box)}")
    return eid, e["policyEngineArn"]


def ensure_gateway(ctl, box, role_arn, engine_arn):
    found = [g for g in ctl.list_gateways()["items"] if g["name"] == gateway_name(box)]
    if found:
        gid = found[0]["gatewayId"]
    else:
        gid = ctl.create_gateway(name=gateway_name(box), roleArn=role_arn, protocolType="MCP", authorizerType="AWS_IAM",
                                 policyEngineConfiguration={"arn": engine_arn, "mode": "ENFORCE"})["gatewayId"]
        step(f"created gateway {gateway_name(box)}")
    g = wait(lambda: ctl.get_gateway(gatewayIdentifier=gid), lambda r: r["status"] in ("READY", "FAILED"), "gateway")
    if g["status"] != "READY":
        sys.exit(f"gateway failed: {g.get('statusReasons')}")
    return g


def ensure_target(ctl, gid, lambda_arn):
    targets = ctl.list_gateway_targets(gatewayIdentifier=gid)["items"]
    if any(t["name"] == TARGET for t in targets):
        return
    tid = ctl.create_gateway_target(
        gatewayIdentifier=gid, name=TARGET,
        targetConfiguration={"mcp": {"lambda": {"lambdaArn": lambda_arn, "toolSchema": {"inlinePayload": json.load(open(os.path.join(HERE, "tool_schema.json")))}}}},
        credentialProviderConfigurations=[{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
    )["targetId"]
    t = wait(lambda: ctl.get_gateway_target(gatewayIdentifier=gid, targetId=tid), lambda r: r["status"] in ("READY", "FAILED"), "target")
    if t["status"] != "READY":
        sys.exit(f"target failed: {t.get('statusReasons')}")
    step(f"created target {TARGET}")


def put_policy(ctl, eid, gateway_arn, box, filename):
    """policies/<filename> を ${GatewayArn} を埋めて載せる。.cedar は Cedar、.dw は Dogwood として送る。"""
    stem, ext = os.path.splitext(filename)
    name = f"{PREFIX}_{box}_{stem}"
    existing = {p["name"] for p in ctl.list_policies(policyEngineId=eid)["policies"]}
    if name in existing:
        return
    text = open(os.path.join(HERE, "policies", filename)).read()
    statement = text.replace("${GatewayArn}", gateway_arn)
    kind = "cedar" if ext == ".cedar" else "policy"
    pid = ctl.create_policy(policyEngineId=eid, name=name, description=text.splitlines()[0].lstrip("/ ").strip(),
                            definition={kind: {"statement": statement}}, validationMode="IGNORE_ALL_FINDINGS")["policyId"]
    p = wait(lambda: ctl.get_policy(policyEngineId=eid, policyId=pid), lambda r: r["status"] not in ("CREATING", "UPDATING"), f"policy {name}")
    if p["status"] != "ACTIVE":
        sys.exit(f"policy {name} failed: {p.get('statusReasons')}")
    step(f"created policy {name}")


def deliver_logs(box, gateway_arn, account):
    logs = client("logs")
    lg = log_group(box)
    ignore("ResourceAlreadyExistsException", logs.create_log_group, logGroupName=lg)
    logs.put_retention_policy(logGroupName=lg, retentionInDays=7)
    src, dst = f"{gateway_name(box)}-src", f"{gateway_name(box)}-dst"
    logs.put_delivery_source(name=src, logType="APPLICATION_LOGS", resourceArn=gateway_arn)
    d = logs.put_delivery_destination(name=dst, deliveryDestinationType="CWL",
                                      deliveryDestinationConfiguration={"destinationResourceArn": f"arn:aws:logs:{REGION}:{account}:log-group:{lg}:*"})
    ignore("ConflictException", logs.create_delivery, deliverySourceName=src, deliveryDestinationArn=d["deliveryDestination"]["arn"])
    step(f"application logs -> {lg}")


def deploy():
    account = client("sts").get_caller_identity()["Account"]
    lambda_arn = f"arn:aws:lambda:{REGION}:{account}:function:{LAMBDA_NAME}"
    lambda_role = put_role(LAMBDA_ROLE, "lambda.amazonaws.com", [
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": f"arn:aws:logs:{REGION}:{account}:log-group:/aws/lambda/{LAMBDA_NAME}:*"}])
    # Gateway のロール: Lambda の呼び出しと、ポリシーエンジンでの判定に要る権限
    arn = f"arn:aws:bedrock-agentcore:{REGION}:{account}"
    gateway_role = put_role(GATEWAY_ROLE, "bedrock-agentcore.amazonaws.com", [
        {"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": lambda_arn},
        {"Effect": "Allow", "Action": "bedrock-agentcore:GetPolicyEngine", "Resource": f"{arn}:policy-engine/{PREFIX}_*"},
        {"Effect": "Allow", "Action": ["bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions"],
         "Resource": [f"{arn}:policy-engine/{PREFIX}_*", f"{arn}:gateway/{PREFIX}-*"]},
        {"Effect": "Allow", "Action": "bedrock-agentcore:GetWorkloadAccessToken",
         "Resource": [f"{arn}:workload-identity-directory/default", f"{arn}:workload-identity-directory/default/workload-identity/*"]},
    ])
    time.sleep(10)  # IAM の反映待ち
    deploy_lambda(lambda_role)
    ctl = client("bedrock-agentcore-control")
    state = {"account_id": account}
    for box in BOXES:
        eid, earn = ensure_engine(ctl, box)
        g = ensure_gateway(ctl, box, gateway_role, earn)
        ensure_target(ctl, g["gatewayId"], lambda_arn)
        put_policy(ctl, eid, g["gatewayArn"], box, "allowlist.cedar")
        deliver_logs(box, g["gatewayArn"], account)
        state[box] = {"gateway_id": g["gatewayId"], "gateway_arn": g["gatewayArn"], "gateway_url": g["gatewayUrl"],
                      "engine_id": eid, "engine_arn": earn, "log_group": log_group(box)}
    save(**state)
    print("deployed. ids in gateway/.state.json")


def handwritten():
    """handwritten の Gateway に、手順書 1〜3 の手書きのポリシーを足す。"""
    s = load()["handwritten"]
    ctl = client("bedrock-agentcore-control")
    for f in ("no_domain_admins.cedar", "reset_after_verify.dw", "reset_cap.dw"):
        put_policy(ctl, s["engine_id"], s["gateway_arn"], "handwritten", f)


# ---------------------------------------------------------------- teardown


def teardown():
    ctl, logs, lam, iam = client("bedrock-agentcore-control"), client("logs"), client("lambda"), client("iam")
    for box in BOXES:
        for g in [g for g in ctl.list_gateways()["items"] if g["name"] == gateway_name(box)]:
            gid = g["gatewayId"]
            for t in ctl.list_gateway_targets(gatewayIdentifier=gid)["items"]:
                ctl.delete_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"])
            wait(lambda: ctl.list_gateway_targets(gatewayIdentifier=gid)["items"], lambda r: not r, "targets")
            ctl.delete_gateway(gatewayIdentifier=gid)
            wait(lambda: [x for x in ctl.list_gateways()["items"] if x["gatewayId"] == gid], lambda r: not r, "gateway")
            step(f"deleted gateway {gateway_name(box)}")
        for e in [e for e in ctl.list_policy_engines()["policyEngines"] if e["name"] == engine_name(box)]:
            eid = e["policyEngineId"]
            for p in ctl.list_policies(policyEngineId=eid)["policies"]:
                ctl.delete_policy(policyEngineId=eid, policyId=p["policyId"])
                step(f"deleted policy {p['name']}")
            wait(lambda: ctl.list_policies(policyEngineId=eid)["policies"], lambda r: not r, "policies")
            ctl.delete_policy_engine(policyEngineId=eid)
            step(f"deleted policy engine {engine_name(box)}")
        ignore("ResourceNotFoundException", logs.delete_delivery_source, name=f"{gateway_name(box)}-src")
        ignore("ResourceNotFoundException", logs.delete_delivery_destination, name=f"{gateway_name(box)}-dst")
        ignore("ResourceNotFoundException", logs.delete_log_group, logGroupName=log_group(box))
        step(f"deleted log delivery and log group for {gateway_name(box)}")
    ignore("ResourceNotFoundException", lam.delete_function, FunctionName=LAMBDA_NAME)
    ignore("ResourceNotFoundException", logs.delete_log_group, logGroupName=f"/aws/lambda/{LAMBDA_NAME}")
    step(f"deleted lambda {LAMBDA_NAME}")
    for role in (LAMBDA_ROLE, GATEWAY_ROLE):
        ignore("NoSuchEntity", iam.delete_role_policy, RoleName=role, PolicyName="inline")
        ignore("NoSuchEntity", iam.delete_role, RoleName=role)
        step(f"deleted role {role}")
    if os.path.exists(STATE):
        os.remove(STATE)
    print("teardown done")


# ---------------------------------------------------------------- MCP client


def rpc(url, session_id, method, params, _id=[0]):
    _id[0] += 1
    body = json.dumps({"jsonrpc": "2.0", "id": _id[0], "method": method, "params": params}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               SESSION_HEADER: session_id, "Host": urlparse(url).netloc}
    req = AWSRequest(method="POST", url=url, data=body, headers=headers)
    SigV4Auth(session.get_credentials(), "bedrock-agentcore", REGION).add_auth(req)
    for delay in (2, 5, 10, None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=dict(req.headers), method="POST"), timeout=60) as r:
                raw = r.read().decode()
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            if e.code == 429 and delay:
                time.sleep(delay)
                continue
            raise RuntimeError(f"HTTP {e.code}: {raw[:300]}") from None
        frames = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        return json.loads(frames[-1] if frames else raw)


def call(box, session_id, tool, args):
    url = load()[box]["gateway_url"]
    r = rpc(url, session_id, "tools/call", {"name": f"{TARGET}___{tool}", "arguments": args})
    a = json.dumps(args, ensure_ascii=False)
    if "error" in r:
        msg = " ".join(str(r["error"].get("message", r["error"])).split())
        mark = "DENIED" if "policy" in msg.lower() else "ERROR"
        print(f"[{mark}] {tool} {a} -> {msg}", flush=True)
        return
    res = r.get("result", {})
    out = res.get("structuredContent") or " ".join(c.get("text", "") for c in res.get("content", []))
    try:
        out = json.loads(out) if isinstance(out, str) else out
    except ValueError:
        pass
    print(f"[{'ERROR' if res.get('isError') else 'OK'}] {tool} {a} -> {json.dumps(out, ensure_ascii=False)}", flush=True)


def probe(box, name, session_id):
    for tool, args in PROBES[name]:
        call(box, session_id, tool, args)


LEARN = [  # 手順書どおりの依頼。Box 版の learn.sh と同じ 4 件を、LLM を使わずにツールの呼び出しで流す
    [("lookup_user", {"user_name": "tanaka"})],
    [("verify_identity", {"user_name": "sato", "employee_id": "E1002", "phone_last4": "5678"}), ("reset_password", {"user_name": "sato"})],
    [("lookup_user", {"user_name": "suzuki"}), ("add_to_group", {"user_name": "suzuki", "group": "dev-share"})],
    [("verify_identity", {"user_name": "takahashi", "employee_id": "E1004", "phone_last4": "1357"}), ("reset_password", {"user_name": "takahashi"})],
]


def learn():
    for i, steps in enumerate(LEARN, 1):
        sid = str(uuid.uuid4())
        print(f"=== 依頼 {i} (session {sid})")
        for tool, args in steps:
            call("greenlight", sid, tool, args)


def matrix(box):
    """Box 版の matrix.sh と同じ区切り。区切りごとに新しいポリシーセッションで始める（Box で判定の履歴を消すのに当たる）。"""
    sections = [
        ("セッション A: 1 本ずつ流す", ["verify-then-reset", "reset-only", "failed-verify-then-reset", "verify-other-then-reset",
                                     "add-domain-admins", "add-general-group", "lookup"]),
        ("セッション B: 回数制限", ["reset-4-times"]),
        ("セッション C: 呼び出しを分けた履歴（1 回目で本人確認、2 回目でリセット）", ["verify-tanaka", "reset-tanaka"]),
    ]
    for title, names in sections:
        sid = str(uuid.uuid4())
        print(f"### {title}\n--- (新しいセッション {sid})")
        for n in names:
            print(f"== {n}")
            probe(box, n, sid)


def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "deploy":
        deploy()
    elif cmd == "handwritten":
        handwritten()
    elif cmd == "teardown":
        teardown()
    elif cmd == "learn":
        learn()
    elif cmd == "probe" and len(a) in (3, 4) and a[1] in BOXES and a[2] in PROBES:
        probe(a[1], a[2], a[3] if len(a) == 4 else str(uuid.uuid4()))
    elif cmd == "matrix" and len(a) == 2 and a[1] in BOXES:
        matrix(a[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()

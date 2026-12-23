"""Prividium Core in front of a single-validator Besu QBFT node. Who can read Alice's payment to Bob?"""
import json, os, re, shutil, subprocess, time, urllib.request, urllib.error
from pathlib import Path
from eth_account import Account
from eth_account.messages import encode_defunct

BESU, CORE = os.environ["BESU"], Path(os.environ["CORE"])
HERE = Path(__file__).resolve().parent; R = HERE / "sandbox"
NODE, API, NOTE = "http://127.0.0.1:8545", "http://127.0.0.1:8000", b"invoice 42 secret note"
DB = "postgres://canton:canton@127.0.0.1:5432/prividium_test"
C = "0x1000000000000000000000000000000000000001"   # test contract: runtime code is a single STOP
U = {n: Account.create() for n in ["admin", "alice", "bob", "carol", "auditor"]}
procs = []

def http(url, body=None, token=None, method=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, raw

def rpc(url, method, params, token=None):
    return http(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, token)

def wait(fn):
    for _ in range(120):
        try:
            if fn(): return
        except Exception: pass
        time.sleep(1)
    raise SystemExit("timeout, see sandbox/*.log")

def login(name):
    a = U[name]
    s, m = http(f"{API}/api/siwe-messages/", {"address": a.address, "domain": "localhost:3000"}); assert s == 200, m
    sig = "0x" + a.sign_message(encode_defunct(text=m["msg"])).signature.hex().removeprefix("0x")
    s, r = http(f"{API}/api/auth/login/crypto-native", {"message": m["msg"], "signature": sig, "nonceToken": m["nonceToken"]})
    assert s == 200, (name, r); return r["token"]

shutil.rmtree(R, ignore_errors=True); R.mkdir()
try:
    (R/"qbft.json").write_text(json.dumps({"genesis": {"config": {"chainId": 1337, "berlinBlock": 0,
        "qbft": {"blockperiodseconds": 2, "epochlength": 30000, "requesttimeoutseconds": 4}},
        "gasLimit": "0x1fffffffffffff", "difficulty": "0x1",
        "mixHash": "0x63746963616c2062797a616e74696e65206661756c7420746f6c6572616e6365",
        "alloc": {U["alice"].address[2:]: {"balance": "0xde0b6b3a7640000"}, C[2:]: {"balance": "0x0", "code": "0x00"}}},
        "blockchain": {"nodes": {"generate": True, "count": 1}}}))
    subprocess.run([BESU, "operator", "generate-blockchain-config", f"--config-file={R/'qbft.json'}",
        f"--to={R/'gen'}", "--private-key-file-name=key"], check=True, capture_output=True,
        env={**os.environ, "JAVA_OPTS": "-Xmx500m"})
    key = next((R/"gen/keys").iterdir()) / "key"
    procs.append(subprocess.Popen([BESU, f"--data-path={R/'data'}", f"--genesis-file={R/'gen/genesis.json'}",
        f"--node-private-key-file={key}", "--discovery-enabled=false", "--min-gas-price=0", "--rpc-http-enabled",
        "--rpc-http-api=ETH,NET,WEB3,DEBUG,TXPOOL"], env={**os.environ, "JAVA_OPTS": "-Xmx500m"},
        stdout=open(R/"besu.log", "w"), stderr=subprocess.STDOUT))
    wait(lambda: int(rpc(NODE, "eth_blockNumber", [])[1]["result"], 16) >= 1)

    env = dict(os.environ)
    for line in (CORE/"apps/permissions-api/.env.example").read_text().splitlines():
        if re.match(r"^[A-Z0-9_]+=", line):
            k, v = line.split("=", 1); env[k] = v.strip('"')
    env.update(SEQUENCER_RPC_URL=NODE, TARGET_CHAIN_TYPE="besu", DATABASE_URL=DB, AUTH_METHODS="crypto_native",
               SIWE_CHAIN_ID="1337", CRYPTO_NATIVE_ADMIN_WALLETS=U["admin"].address, FAUCET_ENABLED="false",
               LOG_LEVEL="info", BUNDLER_ENABLED="false")
    for c in ["db:migrate", "db:seed"]:
        subprocess.run(["pnpm", "--filter", "@repo/permissions-api", c], cwd=CORE, env=env, check=True,
                       capture_output=True)
    procs.append(subprocess.Popen(["pnpm", "--filter", "@repo/permissions-api", "dev"], cwd=CORE, env=env,
        stdout=open(R/"api.log", "w"), stderr=subprocess.STDOUT, start_new_session=True))
    wait(lambda: rpc(f"{API}/rpc", "eth_chainId", [])[0] == 200)

    T = {"admin": login("admin")}
    s, roles = http(f"{API}/api/roles/", token=T["admin"])
    user_role = next(r for r in roles["items"] if r["roleName"] == "user")["id"]
    ids = {}
    for n in ["alice", "bob", "carol", "auditor"]:
        s, u = http(f"{API}/api/users/", {"displayName": n, "roles": [user_role], "wallets": [U[n].address]}, T["admin"])
        assert s == 201, u
        ids[n] = u["id"]; T[n] = login(n)

    from eth_abi import encode
    from eth_utils import keccak
    nonce = [0]
    def send(label, to, value, data):
        tx = U["alice"].sign_transaction({"chainId": 1337, "nonce": nonce[0], "to": to, "value": value,
                                          "gas": 100000, "gasPrice": 0, "data": data})
        s, r = rpc(f"{API}/rpc", "eth_sendRawTransaction", ["0x" + tx.raw_transaction.hex().removeprefix("0x")], T["alice"])
        print(f"  {label}: {'accepted' if 'result' in r else 'refused: ' + r['error']['message']}")
        if "result" not in r: return None
        nonce[0] += 1
        wait(lambda: rpc(NODE, "eth_getTransactionReceipt", [r["result"]])[1]["result"])
        return r["result"]

    sig = "recordPayment(address,uint256,string)"
    selector = "0x" + keccak(text=sig)[:4].hex()
    data = selector + encode(["address", "uint256", "string"], [U["bob"].address, 425, NOTE.decode()]).hex()

    print("== Alice sends through the proxy ==")
    send("native transfer with the note as input data", U["bob"].address, 425, NOTE)
    send("recordPayment before the contract is registered", C, 0, data)
    s, r = http(f"{API}/api/contracts/", {"contractAddress": C, "name": "Payments", "description": "test",
        "disclosureStartBlock": "0x0", "abi": json.dumps([{"type": "function", "name": "recordPayment",
        "stateMutability": "nonpayable", "outputs": [], "inputs": [{"name": "to", "type": "address"},
        {"name": "amount", "type": "uint256"}, {"name": "note", "type": "string"}]}])}, T["admin"])
    assert s == 201, (s, r)
    s, r = http(f"{API}/api/contract-permissions/", {"contractAddress": C, "methodSelector": selector,
        "functionSignature": sig, "accessType": "write", "ruleType": "public", "roles": [],
        "argumentRestrictions": []}, T["admin"])
    assert s == 201, (s, r)
    record = send("recordPayment after registration with a permission", C, 0, data)
    plain = send("native transfer of 425 wei to Bob, no data", U["bob"].address, 425, b"")

    def ask(url, method, params, token, fmt):
        s, r = rpc(url, method, params, token)
        if isinstance(r, dict) and "result" in r:
            return "null" if r["result"] is None else fmt(r["result"])
        e = r.get("error", r) if isinstance(r, dict) else r
        return f"refused ({s}: {str(e.get('message', e) if isinstance(e, dict) else e)[:50]})"

    def describe(url, token):
        return " | ".join([
            "note record: " + ask(url, "eth_getTransactionByHash", [record], token, lambda t: f"note visible={NOTE.hex() in t['input']}"),
            "plain transfer: " + ask(url, "eth_getTransactionByHash", [plain], token, lambda t: f"visible, value={int(t['value'], 16)}"),
            "alice balance: " + ask(url, "eth_getBalance", [U["alice"].address, "latest"], token, lambda v: str(int(v, 16)))])

    def show(title, who):
        print(f"\n== {title} ==")
        for n in who:
            print(f"  {n:10} {describe(f'{API}/rpc', T.get(n))}")

    show("Through the Prividium proxy", ["alice", "bob", "carol", "auditor", "anonymous", "admin"])

    def set_roles(roles):
        s, r = http(f"{API}/api/users/{ids['auditor']}", {"displayName": "auditor", "wallets": [U["auditor"].address], "roles": roles}, T["admin"], "PUT")
        assert s in (200, 204), (s, r)

    s, role = http(f"{API}/api/roles/", {"roleName": "tx-auditor",
                   "systemPermissions": ["rpc_read_eth_getTransactionByHash"]}, T["admin"]); assert s == 201, role
    set_roles([user_role, role["id"]]); T["auditor"] = login("auditor")
    show("Auditor given only rpc_read_eth_getTransactionByHash", ["auditor"])
    s, full = http(f"{API}/api/roles/", {"roleName": "full-auditor",
                   "systemPermissions": ["full_read_access"]}, T["admin"]); assert s == 201, full
    set_roles([user_role, full["id"]]); T["auditor"] = login("auditor")
    show("Auditor given full_read_access", ["auditor"])
    old = T["auditor"]; set_roles([user_role])
    show("Auditor role removed (same session)", ["auditor"])

    print("\n== Directly to the Besu node, no login ==")
    print("  anyone    ", describe(NODE, None))
finally:
    for p in procs[1:]:
        try: os.killpg(p.pid, 15)
        except Exception: pass
    for p in procs[:1]: p.terminate()

import asyncio, base64, hashlib, hmac, json, os, secrets, threading, time, uuid
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
from typing import Optional
import httpx
from fastapi import FastAPI, Header, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from core import SCHEMA, db, now, JWT_SECRET, SERVICE_SECRET, REGIONS, migrate_legacy_sqlite

REGION = os.getenv("REGION", "africa").lower()
PORTS = {r: p for r, (_, p) in [(r, v) for r, v in REGIONS.items()]}
started = time.time()

app = FastAPI(title=f"Global Scale Bank - {REGION.title()} Node")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

def uid(prefix=""):
    return prefix + uuid.uuid4().hex

def pbkdf2(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120000).hex()
    return f"pbkdf2${salt}${digest}"

def verify_password(password, stored):
    try:
        _, salt, expected = stored.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 120000).hex()
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False

def b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()

def jwt_create(payload):
    header = b64({"alg":"HS256","typ":"JWT"})
    body = b64(payload)
    sig = base64.urlsafe_b64encode(hmac.new(JWT_SECRET.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{header}.{body}.{sig}"

def jwt_verify(token):
    try:
        header, body, sig = token.split(".")
        expected = base64.urlsafe_b64encode(hmac.new(JWT_SECRET.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
        if not hmac.compare_digest(sig, expected): raise ValueError()
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body)%4)))
        if payload.get("exp", 0) < int(time.time()): raise ValueError()
        return payload
    except Exception:
        raise HTTPException(401, "Invalid or expired token")

def current_user(authorization: Optional[str] = Header(None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication required")
    return jwt_verify(authorization[7:])

def audit(actor, region, action, resource="", details=None):
    with db(REGION) as c:
        c.execute("INSERT INTO audit VALUES(?,?,?,?,?,?,?)",
                   (uid("aud-"), actor, region, action, resource, json.dumps(details or {}), now()))
        c.commit()

def init_db():
    with db(REGION) as c:
        c.executescript(SCHEMA)
        migrate_legacy_sqlite(c)
        c.execute("UPDATE transfers SET state='PENDING',failure_reason=NULL WHERE state='QUARANTINED'")
        c.execute("UPDATE outbox SET status='LEGACY' WHERE status='PENDING' AND id <> 'box-' || transfer_id "
                  "AND transfer_id IN (SELECT id FROM transfers WHERE state='PENDING')")
        c.execute("INSERT OR IGNORE INTO node_state(region,operational,state,last_heartbeat,uptime_seconds) VALUES(?,?,?,?,?)",
                  (REGION, 1, "ACTIVE", now(), 0))
        if c.execute("SELECT count(*) AS count FROM users").fetchone()["count"] == 0:
            seed(c)
        c.commit()

def seed(c):
    demo = [
        ("supreme", "admin@bank.local", "Admin Supremo", "SUPER_ADMIN"),
        (f"{REGION}-admin", f"admin.{REGION}@bank.local", f"Administrador {REGION.title()}", "REGIONAL_ADMIN"),
        (f"{REGION}-auditor", f"auditor.{REGION}@bank.local", "Auditor Regional", "AUDITOR"),
        ("eu", "eu.client@bank.local", "Cliente Europa", "CLIENT"),
        ("af", "af.client@bank.local", "Cliente Africa", "CLIENT"),
        ("am", "am.client@bank.local", "Cliente America", "CLIENT"),
    ]
    region_users = {
        "africa": ["af"],
        "america": ["am"],
        "europe": ["eu"],
    }
    for suffix,email,name,role in demo:
        ur = REGION
        if role == "SUPER_ADMIN": ur = "global"
        if role == "CLIENT":
            ur = {"eu":"europe","af":"africa","am":"america"}[suffix]
        if role == "CLIENT" and ur != REGION: continue
        uidv = uid("usr-")
        c.execute("INSERT OR IGNORE INTO users VALUES(?,?,?,?,?,?,?)",
                  (uidv,email,pbkdf2("Demo@123"),name,role,ur,1))
        if role == "CLIENT":
            user = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            aid = uid("acc-")
            c.execute("INSERT OR IGNORE INTO accounts(id,user_id,region,number,currency,balance_cents,available_cents,status) VALUES(?,?,?,?,?,?,?,?)",
                      (aid,user["id"],REGION,{"africa":"AF-100001","america":"AM-100001","europe":"EU-100001"}[REGION],"USD",1000000,1000000,"ACTIVE"))

init_db()

def sign_payload(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(SERVICE_SECRET.encode(), raw, hashlib.sha256).hexdigest()

def service_url(region):
    port = REGIONS[region][1]
    return f"http://{region}:{port}"

def add_event(region, transfer_id, event, details):
    with db(region) as c:
        c.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",
                  (uid("evt-"),region,transfer_id,event,json.dumps(details),now()))
        c.commit()

def reserve_source(c, account, amount, transfer_id):
    if account["available_cents"] < amount:
        raise ValueError("Insufficient available balance")
    c.execute("UPDATE accounts SET available_cents=available_cents-? WHERE id=?", (amount,account["id"]))
    balance = c.execute("SELECT balance_cents FROM accounts WHERE id=?", (account["id"],)).fetchone()["balance_cents"]
    c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
              (uid("ldg-"),transfer_id,account["id"],REGION,"RESERVE",amount,balance,now()))
    c.commit()

@app.post("/api/auth/login")
def login(payload: dict):
    email = payload.get("email","").lower().strip()
    password = payload.get("password","")
    with db(REGION) as c:
        user = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        raise HTTPException(401,"Invalid credentials")
    token = jwt_create({"sub":user["id"],"email":user["email"],"role":user["role"],"region":user["region"],"exp":int(time.time())+28800})
    return {"token":token,"user":{"id":user["id"],"name":user["name"],"email":user["email"],"role":user["role"],"region":user["region"]}}

@app.get("/api/me")
def me(user=Depends(current_user)):
    with db(REGION) as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user["sub"],)).fetchone()
    if not row: raise HTTPException(404,"User not found")
    return {"id":row["id"],"name":row["name"],"email":row["email"],"role":row["role"],"region":row["region"]}

@app.get("/api/accounts")
def accounts(user=Depends(current_user)):
    if user["role"] not in ("SUPER_ADMIN","REGIONAL_ADMIN","AUDITOR","CLIENT"):
        raise HTTPException(403)
    if user["role"] == "CLIENT":
        sql, par = "SELECT * FROM accounts WHERE user_id=?", (user["sub"],)
    elif user["role"] == "SUPER_ADMIN":
        sql, par = "SELECT * FROM accounts", ()
    else:
        sql, par = "SELECT * FROM accounts WHERE region=?", (REGION,)
    with db(REGION) as c:
        rows = c.execute(sql,par).fetchall()
    return [dict(r) for r in rows]

ALLOWED_TRANSITIONS = {
    "CREATED": {"PENDING","FAILED"},
    "PENDING": {"PROCESSING","FAILED"},
    "PROCESSING": {"COMPLETED","FAILED","REROUTED","REVERSED"},
    "REROUTED": {"COMPLETED","FAILED"},
    "COMPLETED": set(),
    "FAILED": {"PENDING","PROCESSING","REVERSED"},
    "REVERSED": set(),
}

def transition(c, transfer_id, state, reason=None):
    row = c.execute("SELECT state FROM transfers WHERE id=?", (transfer_id,)).fetchone()
    if not row: raise ValueError("Transfer not found")
    if state not in ALLOWED_TRANSITIONS.get(row["state"], set()):
        raise ValueError(f"Forbidden transition {row['state']} -> {state}")
    c.execute("UPDATE transfers SET state=?,failure_reason=?,processed_at=? WHERE id=?",
              (state,reason,now() if state in ("COMPLETED","FAILED","REVERSED") else None,transfer_id))

@app.post("/api/transfers")
def create_transfer(payload: dict, user=Depends(current_user)):
    if user["role"] not in ("CLIENT","SUPER_ADMIN","REGIONAL_ADMIN"): raise HTTPException(403)
    source_number = payload["source_account"]
    destination_number = payload["destination_account"]
    try:
        amount_value=Decimal(str(payload["amount"]))
        if not amount_value.is_finite() or amount_value<=0 or amount_value.as_tuple().exponent < -2:
            raise ValueError()
        amount=int(amount_value*100)
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(400,"Valor inválido. Use um montante positivo com até duas casas decimais.")
    destination_region = payload["destination_region"].lower()
    if destination_region not in REGIONS:
        raise HTTPException(400,"Região de destino inválida.")
    idempotency = payload.get("idempotency_key") or uid("idem-")
    description = payload.get("description","")
    with db(REGION) as c:
        existing = c.execute("SELECT * FROM transfers WHERE idempotency_key=?", (idempotency,)).fetchone()
        if existing:
            result = dict(existing)
            route = c.execute(
                "SELECT destination_region FROM outbox WHERE transfer_id=? AND id=? "
                "AND status IN ('PENDING','DELIVERED')",
                (existing["id"],"box-"+existing["id"]),
            ).fetchone()
            result["failover_region"] = route["destination_region"] if route else None
            return result
        source = c.execute("SELECT * FROM accounts WHERE number=?", (source_number,)).fetchone()
        if not source: raise HTTPException(404,"Source account not found")
        if user["role"] == "CLIENT" and source["user_id"] != user["sub"]: raise HTTPException(403)
        if source["region"] != REGION: raise HTTPException(403,"Account does not belong to this node")
        if amount <= 0: raise HTTPException(400,"Amount must be positive")
        tid = uid("txn-")
        c.execute("INSERT INTO transfers(id,idempotency_key,source_account,source_user,source_region,destination_account,destination_user,destination_region,amount_cents,currency,type,description,reference,state,failure_reason,created_at,processed_at,retry_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid,idempotency,source["id"],source["user_id"],REGION,destination_number,None,destination_region,amount,"USD","REGIONAL" if destination_region==REGION else "INTER_REGIONAL",description,uid("ref-"),"CREATED",None,now(),None,0))
        try:
            reserve_source(c,source,amount,tid)
            transition(c,tid,"PENDING")
        except ValueError as e:
            transition(c,tid,"FAILED",str(e))
            c.commit()
            raise HTTPException(400,str(e))
        c.commit()
    add_event(REGION,tid,"CREATED",{"amount":amount,"destination":destination_region})
    process_transfer(tid)
    with db(REGION) as c:
        result = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        route = c.execute(
            "SELECT destination_region FROM outbox WHERE transfer_id=? AND id=? "
            "AND status IN ('PENDING','DELIVERED')",
            (tid,"box-"+tid),
        ).fetchone()
    result = dict(result)
    result["failover_region"] = route["destination_region"] if route else None
    return result

@app.post("/api/inter-region/incoming")
async def incoming(request: Request, x_node_signature: str = Header(None)):
    raw = await request.body()
    expected = hmac.new(SERVICE_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not x_node_signature or not hmac.compare_digest(x_node_signature,expected):
        raise HTTPException(401,"Invalid inter-node signature")
    payload = json.loads(raw)
    tid = payload["id"]
    amount = int(payload["amount_cents"])
    destination_number = payload["destination_account"]
    with db(REGION) as c:
        existing = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        if existing:
            return {"id":tid,"status":existing["state"],"duplicate":True}
        account = c.execute("SELECT * FROM accounts WHERE number=?", (destination_number,)).fetchone()
        if not account: raise HTTPException(404,"Destination account not found")
        c.execute("INSERT INTO transfers(id,idempotency_key,source_account,source_user,source_region,destination_account,destination_user,destination_region,amount_cents,currency,type,description,reference,state,failure_reason,created_at,processed_at,retry_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (tid,tid,payload["source_account"],payload["source_user"],payload["source_region"],account["id"],account["user_id"],REGION,amount,payload["currency"],"INTER_REGIONAL",payload["description"],payload["reference"],"PROCESSING",None,payload["created_at"],None,0))
        c.execute("UPDATE accounts SET balance_cents=balance_cents+?,available_cents=available_cents+? WHERE id=?", (amount,amount,account["id"]))
        balance = c.execute("SELECT balance_cents FROM accounts WHERE id=?", (account["id"],)).fetchone()["balance_cents"]
        c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
                  (uid("ldg-"),tid,account["id"],REGION,"CREDIT",amount,balance,now()))
        transition(c,tid,"COMPLETED")
        c.commit()
    add_event(REGION,tid,"CREDIT_CONFIRMED",{"node":REGION,"amount":amount})
    return {"id":tid,"status":"COMPLETED","node":REGION}

@app.post("/api/inter-region/failover")
async def incoming_failover(request: Request, x_node_signature: str = Header(None)):
    raw = await request.body()
    expected = hmac.new(SERVICE_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not x_node_signature or not hmac.compare_digest(x_node_signature,expected):
        raise HTTPException(401,"Invalid inter-node signature")
    payload = json.loads(raw)
    return {"id":payload["id"],"status":store_failover_credit(payload),"node":REGION}

@app.get("/api/inter-region/failover/{tid}")
def failover_status(tid: str, x_service_secret: str = Header(None)):
    if x_service_secret != SERVICE_SECRET:
        raise HTTPException(403)
    with db(REGION) as c:
        row = c.execute("SELECT status FROM failover_credits WHERE transfer_id=?", (tid,)).fetchone()
    if not row:
        raise HTTPException(404,"Failover transfer not found")
    return {"id":tid,"status":row["status"],"node":REGION}

def process_transfer(tid):
    with db(REGION) as c:
        t = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        if not t: return
        if t["state"] in ("COMPLETED","FAILED","REVERSED","REROUTED"): return
        destination_region = t["destination_region"]
        if t["state"] != "PROCESSING":
            transition(c,tid,"PROCESSING")
            c.commit()
    add_event(REGION,tid,"PROCESSING_STARTED",{"destination":destination_region})
    if destination_region == REGION:
        complete_local(tid)
        return
    payload = dict(t)
    payload["amount_cents"] = t["amount_cents"]
    with db(REGION) as c:
        route = c.execute("SELECT * FROM outbox WHERE transfer_id=? AND status='PENDING' ORDER BY created_at LIMIT 1", (tid,)).fetchone()
    if route:
        deliver_to_failover(tid, route["destination_region"], json.loads(route["payload"]))
        return
    raw = json.dumps(payload,sort_keys=True,separators=(",",":")).encode()
    sig = hmac.new(SERVICE_SECRET.encode(),raw,hashlib.sha256).hexdigest()
    try:
        probe=httpx.get(f"{service_url(destination_region)}/api/health",timeout=1.2)
    except httpx.RequestError as e:
        route_to_failover(tid, payload, str(e))
        return
    if probe.status_code!=200:
        route_to_failover(tid, payload, f"Destino {destination_region} indisponível (HTTP {probe.status_code})")
        return
    try:
        r = httpx.post(f"{service_url(destination_region)}/api/inter-region/incoming",content=raw,headers={"X-Node-Signature":sig,"Content-Type":"application/json"},timeout=3)
        if 400 <= r.status_code < 500:
            fail_transfer(tid, f"Destino rejeitou a transferência: {r.text}")
            return
        r.raise_for_status()
        if r.json().get("status") != "COMPLETED":
            add_event(REGION,tid,"DESTINATION_RETRY",{"destination":destination_region,"status":r.json().get("status")})
            return
        settle_source_transfer(tid, "COMPLETED")
        add_event(REGION,tid,"TRANSFER_COMPLETED",{"destination_confirmation":True})
        audit(t["source_user"],REGION,"TRANSFER_COMPLETED",tid,{"amount":t["amount_cents"]})
    except httpx.RequestError as e:
        add_event(REGION,tid,"DESTINATION_RETRY",{"destination":destination_region,"error":str(e)})
    except httpx.HTTPStatusError as e:
        if e.response.status_code < 500:
            fail_transfer(tid, f"Destino rejeitou a transferência: {e.response.text}")
        else:
            add_event(REGION,tid,"DESTINATION_RETRY",{"destination":destination_region,"error":str(e)})

def complete_local(tid):
    missing_destination = False
    with db(REGION) as c:
        t = c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        dest = c.execute("SELECT * FROM accounts WHERE number=?", (t["destination_account"],)).fetchone()
        if not dest:
            missing_destination = True
        else:
            source = c.execute("SELECT * FROM accounts WHERE id=?", (t["source_account"],)).fetchone()
            c.execute("UPDATE accounts SET balance_cents=balance_cents-? WHERE id=?", (t["amount_cents"],source["id"]))
            c.execute("UPDATE accounts SET balance_cents=balance_cents+?,available_cents=available_cents+? WHERE id=?", (t["amount_cents"],t["amount_cents"],dest["id"]))
            sb = c.execute("SELECT balance_cents FROM accounts WHERE id=?", (source["id"],)).fetchone()["balance_cents"]
            dbal = c.execute("SELECT balance_cents FROM accounts WHERE id=?", (dest["id"],)).fetchone()["balance_cents"]
            c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",(uid("ldg-"),tid,source["id"],REGION,"DEBIT",t["amount_cents"],sb,now()))
            c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",(uid("ldg-"),tid,dest["id"],REGION,"CREDIT",t["amount_cents"],dbal,now()))
            transition(c,tid,"COMPLETED")
            c.commit()
    if missing_destination:
        fail_transfer(tid,"Destination account not found")
        return
    add_event(REGION,tid,"COMPLETED",{"mode":"local"})

def set_failover_plan(tid, route, payload):
    with db(REGION) as c:
        c.execute(
            "INSERT INTO outbox(id,transfer_id,destination_region,payload,status,attempts,next_attempt,last_error,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT (id) DO UPDATE SET destination_region=EXCLUDED.destination_region,"
            "payload=EXCLUDED.payload,status='PENDING',last_error=NULL",
            ("box-"+tid,tid,route,json.dumps(payload),"PENDING",0,now(),None,now()),
        )
        c.commit()

def route_to_failover(tid, payload, reason=None):
    with db(REGION) as c:
        existing = c.execute("SELECT * FROM outbox WHERE transfer_id=? AND status='PENDING' ORDER BY created_at LIMIT 1", (tid,)).fetchone()
    if existing:
        deliver_to_failover(tid, existing["destination_region"], json.loads(existing["payload"]))
        return

    destination = payload["destination_region"]
    candidates = [r for r in REGIONS if r not in (REGION, destination)]
    backup = None
    for candidate in candidates:
        try:
            response = httpx.get(f"{service_url(candidate)}/api/health", timeout=1.2)
            if response.status_code == 200:
                backup = candidate
                break
        except httpx.RequestError:
            continue
    backup = backup or REGION
    set_failover_plan(tid, backup, payload)
    add_event(REGION,tid,"FAILOVER_SELECTED",{"destination":destination,"backup":backup,"reason":reason})
    deliver_to_failover(tid, backup, payload)

def deliver_to_failover(tid, backup, payload):
    try:
        if backup == REGION:
            status = store_failover_credit(payload)
        else:
            raw = json.dumps(payload,sort_keys=True,separators=(",",":")).encode()
            sig = hmac.new(SERVICE_SECRET.encode(),raw,hashlib.sha256).hexdigest()
            response = httpx.post(
                f"{service_url(backup)}/api/inter-region/failover",
                content=raw,
                headers={"X-Node-Signature":sig,"Content-Type":"application/json"},
                timeout=3,
            )
            response.raise_for_status()
            status = response.json()["status"]
        if status in ("HELD","DELIVERED"):
            settle_source_transfer(tid, "REROUTED", f"Valor protegido na região {backup}; aguarda recuperação de {payload['destination_region']}.")
            add_event(REGION,tid,"TRANSFER_REROUTED",{"backup":backup,"destination":payload["destination_region"]})
            return
    except httpx.RequestError as e:
        reason = str(e)
    except httpx.HTTPStatusError as e:
        if e.response.status_code < 500:
            fail_transfer(tid, f"Região de failover rejeitou o escrow: {e.response.text}")
            with db(REGION) as c:
                c.execute("UPDATE outbox SET status='FAILED',last_error=? WHERE transfer_id=?", (e.response.text,tid))
                c.commit()
            return
        reason = f"HTTP {e.response.status_code}: {e.response.text}"
    else:
        reason = f"Resposta inesperada do nó de failover: {status}"
    with db(REGION) as c:
        c.execute("UPDATE outbox SET attempts=attempts+1,last_error=?,next_attempt=? WHERE transfer_id=? AND status='PENDING'",
                  (reason,now(),tid))
        c.commit()
    add_event(REGION,tid,"FAILOVER_RETRY",{"backup":backup,"error":reason})

def store_failover_credit(payload):
    target = payload["destination_region"]
    if target not in REGIONS or target == REGION:
        raise HTTPException(400,"Invalid failover destination")
    amount = int(payload["amount_cents"])
    if amount <= 0:
        raise HTTPException(400,"Invalid failover amount")
    tid = payload["id"]
    with db(REGION) as c:
        existing = c.execute("SELECT * FROM failover_credits WHERE transfer_id=?", (tid,)).fetchone()
        if existing:
            if existing["destination_region"] != target or existing["amount_cents"] != amount:
                raise HTTPException(409,"Transfer ID already exists with different failover details")
            return existing["status"]
        timestamp = now()
        c.execute("INSERT INTO failover_credits VALUES(?,?,?,?,?,?,?,?)",
                  (tid,target,payload["destination_account"],amount,json.dumps(payload),"HELD",timestamp,timestamp))
        c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
                  (uid("ldg-"),tid,"FAILOVER_HOLD:"+tid,REGION,"FAILOVER_HOLD",amount,amount,timestamp))
        c.commit()
    add_event(REGION,tid,"FAILOVER_CREDIT_HELD",{"destination":target,"amount":amount})
    return "HELD"

def settle_source_transfer(tid, state, reason=None):
    with db(REGION) as c:
        t = c.execute("SELECT * FROM transfers WHERE id=? FOR UPDATE", (tid,)).fetchone()
        if not t or t["state"] in ("COMPLETED","FAILED","REVERSED"):
            return
        if t["state"] == "REROUTED" and state == "COMPLETED":
            transition(c,tid,"COMPLETED")
        elif t["state"] == "PROCESSING":
            c.execute("UPDATE accounts SET balance_cents=balance_cents-? WHERE id=?",
                      (t["amount_cents"],t["source_account"]))
            balance = c.execute("SELECT balance_cents FROM accounts WHERE id=?", (t["source_account"],)).fetchone()["balance_cents"]
            c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
                      (uid("ldg-"),tid,t["source_account"],REGION,"DEBIT",t["amount_cents"],balance,now()))
            transition(c,tid,state,reason)
        else:
            return
        c.commit()

def fail_transfer(tid, reason):
    with db(REGION) as c:
        t = c.execute("SELECT * FROM transfers WHERE id=? FOR UPDATE", (tid,)).fetchone()
        if not t or t["state"] in ("COMPLETED","FAILED","REVERSED","REROUTED"):
            return
        if t["state"] == "PROCESSING":
            c.execute("UPDATE accounts SET available_cents=available_cents+? WHERE id=?",
                      (t["amount_cents"],t["source_account"]))
            available = c.execute("SELECT available_cents FROM accounts WHERE id=?", (t["source_account"],)).fetchone()["available_cents"]
            c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
                      (uid("ldg-"),tid,t["source_account"],REGION,"RELEASE",t["amount_cents"],available,now()))
            transition(c,tid,"FAILED",reason)
            c.commit()
    add_event(REGION,tid,"TRANSFER_FAILED",{"reason":reason})

@app.get("/api/transfers")
def list_transfers(user=Depends(current_user)):
    with db(REGION) as c:
        if user["role"]=="CLIENT":
            rows=c.execute(
                "SELECT t.*,(SELECT o.destination_region FROM outbox o WHERE o.transfer_id=t.id "
                "AND o.id='box-' || t.id AND o.status IN ('PENDING','DELIVERED')) AS failover_region "
                "FROM transfers t WHERE t.source_user=? OR t.destination_user=? ORDER BY t.created_at DESC",
                (user["sub"],user["sub"]),
            ).fetchall()
        elif user["role"]=="SUPER_ADMIN":
            rows=c.execute(
                "SELECT t.*,(SELECT o.destination_region FROM outbox o WHERE o.transfer_id=t.id "
                "AND o.id='box-' || t.id AND o.status IN ('PENDING','DELIVERED')) AS failover_region "
                "FROM transfers t ORDER BY t.created_at DESC",
            ).fetchall()
        else:
            rows=c.execute(
                "SELECT t.*,(SELECT o.destination_region FROM outbox o WHERE o.transfer_id=t.id "
                "AND o.id='box-' || t.id AND o.status IN ('PENDING','DELIVERED')) AS failover_region "
                "FROM transfers t WHERE t.source_region=? OR t.destination_region=? ORDER BY t.created_at DESC",
                (REGION,REGION),
            ).fetchall()
    return [dict(r) for r in rows]

@app.get("/api/transfers/{tid}")
def transfer_detail(tid:str,user=Depends(current_user)):
    with db(REGION) as c:
        t=c.execute("SELECT * FROM transfers WHERE id=?", (tid,)).fetchone()
        if not t: raise HTTPException(404,"Transfer not found")
        route=c.execute(
            "SELECT destination_region FROM outbox WHERE transfer_id=? AND id=? "
            "AND status IN ('PENDING','DELIVERED')",
            (tid,"box-"+tid),
        ).fetchone()
        events=c.execute("SELECT * FROM events WHERE transfer_id=? ORDER BY created_at",(tid,)).fetchall()
    transfer=dict(t)
    transfer["failover_region"]=route["destination_region"] if route else None
    return {"transfer":transfer,"events":[dict(e) for e in events]}

@app.get("/api/health")
def health():
    with db(REGION) as c:
        operational=c.execute("SELECT operational FROM node_state WHERE region=?", (REGION,)).fetchone()
        if not operational or not operational["operational"]:
            return JSONResponse(status_code=503,content={"region":REGION,"state":"INACTIVE","uptime":int(time.time()-started)})
        rerouted=c.execute("SELECT count(*) n FROM transfers WHERE state='REROUTED'").fetchone()["n"]
        failed=c.execute("SELECT count(*) n FROM transfers WHERE state='FAILED'").fetchone()["n"]
    return {"region":REGION,"state":"ACTIVE","uptime":int(time.time()-started),"rerouted":rerouted,"failed":failed}

@app.get("/api/monitor/nodes")
def monitor_nodes(user=Depends(current_user)):
    if user["role"] not in ("SUPER_ADMIN","REGIONAL_ADMIN","AUDITOR"): raise HTTPException(403)
    results=[]
    for region,(name,port) in REGIONS.items():
        start=time.time()
        state="INACTIVE";latency=None
        try:
            r=httpx.get(f"http://{region}:{port}/api/health",timeout=1.2)
            latency=round((time.time()-start)*1000)
            state="ACTIVE" if r.status_code==200 else "INACTIVE"
        except Exception:
            state="INACTIVE"
        with db(REGION) as c:
            if region==REGION:
                counts=c.execute("SELECT state,count(*) n FROM transfers GROUP BY state").fetchall()
                counts={r["state"]:r["n"] for r in counts}
            else:
                counts={"REROUTED":0,"FAILED":0}
        results.append({"region":region,"node":name,"state":state,"latency_ms":latency,"counts":counts})
    return results

@app.get("/api/status/nodes")
def public_node_status():
    results=[]
    for region,(name,port) in REGIONS.items():
        start=time.time()
        try:
            response=httpx.get(f"http://{region}:{port}/api/health",timeout=1.2)
            latency=round((time.time()-start)*1000)
            state="ACTIVE" if response.status_code==200 else "INACTIVE"
        except httpx.RequestError:
            latency=None
            state="INACTIVE"
        results.append({"region":region,"node":name,"state":state,"latency_ms":latency})
    return results

@app.post("/api/admin/nodes/self/active")
def set_self(payload:dict,request:Request):
    if request.headers.get("X-Service-Secret")!=SERVICE_SECRET:
        raise HTTPException(403)
    active=bool(payload.get("active"))
    with db(REGION) as c:
        c.execute("UPDATE node_state SET operational=?,state=?,last_heartbeat=? WHERE region=?",
                  (1 if active else 0,"ACTIVE" if active else "INACTIVE",now(),REGION))
        c.commit()
    audit("SERVICE_CONTROLLER",REGION,"NODE_STATE_CHANGED",REGION,{"active":active})
    return {"region":REGION,"active":active,"state":"ACTIVE" if active else "INACTIVE"}

@app.post("/api/admin/nodes/{target}/active")
def set_node_active(target:str,payload:dict,user=Depends(current_user)):
    if user["role"]!="SUPER_ADMIN": raise HTTPException(403)
    if target not in REGIONS: raise HTTPException(404)
    active=bool(payload.get("active"))
    try:
        port=REGIONS[target][1]
        r=httpx.post(f"http://{target}:{port}/api/admin/nodes/self/active",json={"active":active},headers={"X-Service-Secret":SERVICE_SECRET},timeout=2)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        raise HTTPException(502,f"Could not control {target}: {e}")

@app.get("/api/admin/dashboard")
def dashboard(user=Depends(current_user)):
    if user["role"]!="SUPER_ADMIN": raise HTTPException(403)
    data=[]
    for region in REGIONS:
        try:
            r=httpx.get(f"http://{region}:{REGIONS[region][1]}/api/admin/summary",headers={"X-Service-Secret":SERVICE_SECRET},timeout=1.5)
            if r.status_code==200:data.append(r.json())
        except Exception:
            data.append({"region":region,"status":"INACTIVE","users":0,"accounts":0,"transfers":0,"counts":{}})
    total_users=sum(x["users"] for x in data);total_accounts=sum(x["accounts"] for x in data)
    total_transfers=sum(x["transfers"] for x in data)
    return {"regions":data,"totals":{"users":total_users,"accounts":total_accounts,"transfers":total_transfers}}

@app.get("/api/admin/summary")
def summary(request:Request):
    authorization=request.headers.get("Authorization")
    allowed=request.headers.get("X-Service-Secret")==SERVICE_SECRET
    if authorization and authorization.startswith("Bearer "):
        user=jwt_verify(authorization[7:])
        allowed=user["role"] in ("SUPER_ADMIN","REGIONAL_ADMIN","AUDITOR")
    if not allowed: raise HTTPException(403)
    with db(REGION) as c:
        users=c.execute("SELECT count(*) n FROM users").fetchone()["n"]
        accounts=c.execute("SELECT count(*) n FROM accounts").fetchone()["n"]
        transfers=c.execute("SELECT count(*) n FROM transfers").fetchone()["n"]
        states=c.execute("SELECT state,count(*) n FROM transfers GROUP BY state").fetchall()
    return {"region":REGION,"status":"ACTIVE","users":users,"accounts":accounts,"transfers":transfers,
            "counts":{r["state"]:r["n"] for r in states}}

@app.get("/api/audit")
def audit_log(user=Depends(current_user)):
    if user["role"] not in ("SUPER_ADMIN","REGIONAL_ADMIN","AUDITOR"): raise HTTPException(403)
    with db(REGION) as c:
        rows=c.execute("SELECT * FROM audit ORDER BY created_at DESC LIMIT 500").fetchall()
    return [dict(r) for r in rows]

@app.get("/api/admin/reconcile")
def reconcile(user=Depends(current_user)):
    if user["role"] not in ("SUPER_ADMIN","REGIONAL_ADMIN","AUDITOR"): raise HTTPException(403)
    found=[]
    with db(REGION) as c:
        rows=c.execute("SELECT * FROM transfers WHERE state IN ('PENDING','PROCESSING','REROUTED')").fetchall()
        for t in rows:
            c.execute("INSERT OR IGNORE INTO reconciliation(id,transfer_id,region,kind,details,status,created_at) VALUES(?,?,?,?,?,?,?)",
                      (uid("rec-"),t["id"],REGION,"INCOMPLETE_TRANSFER",json.dumps(dict(t)),"OPEN",now()))
            found.append(dict(t))
        c.commit()
    return {"open_reconciliation_items":found}

def deliver_held_failovers():
    with db(REGION) as c:
        rows=c.execute("SELECT * FROM failover_credits WHERE status='HELD'").fetchall()
    for row in rows:
        target=row["destination_region"]
        payload=json.loads(row["payload"])
        try:
            health=httpx.get(f"{service_url(target)}/api/health",timeout=1)
            if health.status_code!=200:
                continue
            raw=json.dumps(payload,sort_keys=True,separators=(",",":")).encode()
            signature=hmac.new(SERVICE_SECRET.encode(),raw,hashlib.sha256).hexdigest()
            response=httpx.post(
                f"{service_url(target)}/api/inter-region/incoming",
                content=raw,
                headers={"X-Node-Signature":signature,"Content-Type":"application/json"},
                timeout=3,
            )
            response.raise_for_status()
            if response.json().get("status")!="COMPLETED":
                continue
            with db(REGION) as c:
                updated=c.execute("UPDATE failover_credits SET status='DELIVERED',updated_at=? WHERE transfer_id=? AND status='HELD'",
                                  (now(),row["transfer_id"]))
                if updated.rowcount:
                    c.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?)",
                              (uid("ldg-"),row["transfer_id"],"FAILOVER_HOLD:"+row["transfer_id"],REGION,
                               "FAILOVER_RELEASE",row["amount_cents"],0,now()))
                    c.commit()
            add_event(REGION,row["transfer_id"],"FAILOVER_DELIVERED",{"destination":target,"amount":row["amount_cents"]})
        except (httpx.RequestError,httpx.HTTPStatusError):
            continue

def complete_rerouted_transfers():
    with db(REGION) as c:
        rows=c.execute("SELECT * FROM transfers WHERE state='REROUTED'").fetchall()
    for transfer in rows:
        with db(REGION) as c:
            route=c.execute("SELECT * FROM outbox WHERE transfer_id=? ORDER BY created_at LIMIT 1",
                            (transfer["id"],)).fetchone()
        if not route:
            continue
        try:
            if route["destination_region"]==REGION:
                with db(REGION) as c:
                    status=c.execute("SELECT status FROM failover_credits WHERE transfer_id=?",
                                     (transfer["id"],)).fetchone()
                state=status["status"] if status else None
            else:
                response=httpx.get(
                    f"{service_url(route['destination_region'])}/api/inter-region/failover/{transfer['id']}",
                    headers={"X-Service-Secret":SERVICE_SECRET},
                    timeout=1.5,
                )
                response.raise_for_status()
                state=response.json()["status"]
            if state=="DELIVERED":
                settle_source_transfer(transfer["id"],"COMPLETED")
                with db(REGION) as c:
                    c.execute("UPDATE outbox SET status='DELIVERED',last_error=NULL WHERE transfer_id=?",
                              (transfer["id"],))
                    c.commit()
                add_event(REGION,transfer["id"],"TRANSFER_COMPLETED",{"destination_confirmation":True,"via_failover":route["destination_region"]})
            elif state=="FAILED":
                fail_transfer(transfer["id"],"A região de destino rejeitou o crédito após a recuperação.")
        except (httpx.RequestError,httpx.HTTPStatusError):
            continue

async def recovery_worker():
    await asyncio.sleep(3)
    while True:
        try:
            with db(REGION) as c:
                rows=c.execute("SELECT id FROM transfers WHERE state IN ('PENDING','PROCESSING')").fetchall()
            for transfer in rows:
                process_transfer(transfer["id"])
            deliver_held_failovers()
            complete_rerouted_transfers()
        except Exception:
            pass
        await asyncio.sleep(5)

@app.on_event("startup")
async def startup():
    asyncio.create_task(recovery_worker())

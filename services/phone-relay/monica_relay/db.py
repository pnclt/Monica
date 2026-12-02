from __future__ import annotations

import hashlib
import secrets
import struct
import uuid
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import PROTOCOL
from .core import (CAPABILITIES, NAMES, PACKAGE, STATES, TERMINAL, RelayError, canonical,
                   capability, decode_cursor, encode_cursor, exact, fail, identifier,
                   now_ms, png_dimensions, secret, sha, token_digest, uuid_text, validate_command)


def one(c, sql, args=()):
    return c.execute(sql, args).fetchone()


def many(c, sql, args=()):
    return c.execute(sql, args).fetchall()


def audit(c, action, *, account=None, principal=None, device=None, detail=None):
    c.execute("INSERT INTO audit_events(at_ms,account_id,principal_id,device_id,action,detail) VALUES(%s,%s,%s,%s,%s,%s)",
              (now_ms(), account, principal, device, action, Jsonb(detail or {})))


def receipt(row):
    return {k: row[k] for k in ("command_id", "device_id", "delivery_status", "execution_status", "result", "error")}


def lease_json(row):
    return {"lease_id": row["lease_id"], "session_id": row["lease_id"], "fence": row["fence"],
            "expires_at_ms": row["expires_at_ms"], "policy_version": row["policy_version"],
            "target_package": row["target_package"], "allowed_packages": row["packages"],
            "capabilities": row["capabilities"]}


class Database:
    def __init__(self, url: str, artifacts: Path):
        if not url:
            raise ValueError("MONICA_RELAY_DATABASE_URL or configuration database_url is required")
        self.url, self.artifacts = url, artifacts.resolve()
        self.artifacts.mkdir(parents=True, exist_ok=True)

    def connect(self):
        return psycopg.connect(self.url, row_factory=dict_row, connect_timeout=8)

    def migrate(self):
        with self.connect() as c:
            c.execute(Path(__file__).with_name("schema.sql").read_text())
            c.execute(Path(__file__).with_name('managed_agents.sql').read_text())
            c.execute(Path(__file__).with_name('model_jobs.sql').read_text())
            c.execute("INSERT INTO server_secrets(name,value) VALUES('cursor',%s) ON CONFLICT DO NOTHING", (secret("cursor"),))

    def _new_credential(self, c, kind, account, *, device=None, principal=None, parent=None, ttl=604800000, version=1):
        token, identity = secret(kind), str(uuid.uuid4())
        c.execute("INSERT INTO credentials(credential_id,token_hash,kind,account_id,device_id,principal_id,parent_id,expires_at_ms,version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (identity, sha(token), kind, account, device, principal, parent, now_ms()+ttl, version))
        return token

    def _auth(self, c, token, kind):
        from .auth_v2 import TrustedCredential, OwnerCredential
        if isinstance(token, OwnerCredential):
            row=one(c,"SELECT p.* FROM principals p JOIN console_users u USING(principal_id) WHERE p.principal_id=%s AND p.disabled=false",(token.principal_id,))
            if not row or kind!="agent":fail(401,"unauthenticated","Invalid internal owner credential")
            return {**row,"kind":"agent","credential_id":"console:"+row["principal_id"]}
        if isinstance(token, TrustedCredential):
            row=one(c,"SELECT * FROM product_identities WHERE identity_id=%s AND revoked=false",(token.identity_id,))
            if not row or (row["role"]=="agent" and kind!="agent") or (row["role"]=="device" and kind!="device_access"):
                fail(401,"unauthenticated","RSA identity has wrong role or was revoked")
            if row["role"]=="agent":
                p=one(c,"SELECT * FROM principals WHERE principal_id=%s AND disabled=false",(row["principal_id"],))
                if not p:fail(401,"unauthenticated","Agent identity was revoked")
            else:
                d=one(c,"SELECT * FROM devices WHERE device_id=%s",(row["device_id"],))
                if not d or d["credential_version"]!=row["credential_version"]:fail(401,"unauthenticated","Device identity was replaced")
            return {**row,"kind":kind,"credential_id":row["identity_id"],"version":row["credential_version"]}
        row = one(c, "SELECT c.*,p.revoked AS parent_revoked,p.expires_at_ms AS parent_expires FROM credentials c LEFT JOIN credentials p ON p.credential_id=c.parent_id WHERE c.token_hash=%s", (token_digest(token),))
        if not row or row["kind"] != kind or row["revoked"] or row["expires_at_ms"] <= now_ms() or row["parent_revoked"] or (row["parent_expires"] and row["parent_expires"] <= now_ms()):
            fail(401, "unauthenticated", "Invalid, expired or revoked credentials")
        if kind == "agent":
            p = one(c, "SELECT * FROM principals WHERE principal_id=%s", (row["principal_id"],))
            if not p or p["disabled"]:
                fail(401, "unauthenticated", "Invalid or revoked identity")
        else:
            device = one(c, "SELECT * FROM devices WHERE device_id=%s", (row["device_id"],))
            if not device or device["credential_version"] != row["version"]:
                fail(401, "unauthenticated", "Device identity has been replaced")
        return row

    def authenticate(self, token, kind):
        with self.connect() as c:
            return self._auth(c, token, kind)

    def _grant(self, c, actor, device_id, cap=None):
        d = one(c, "SELECT * FROM devices WHERE device_id=%s", (device_id,))
        if not d or d["account_id"] != actor["account_id"]:
            fail(404, "not_found", "Device not found")
        g = one(c, "SELECT * FROM grants WHERE device_id=%s AND principal_id=%s AND revoked=false AND expires_at_ms>%s", (device_id, actor["principal_id"], now_ms()))
        if not g or (cap and cap not in g["capabilities"]):
            fail(403, "forbidden", "Identity lacks the required device capability")
        return d, g

    def bootstrap(self, account, device_id, packages, capabilities, agent_packages=None, agent_capabilities=None):
        identifier(account);identifier(device_id)
        if not packages or any(not PACKAGE.fullmatch(p) for p in packages) or not set(capabilities) <= CAPABILITIES:
            raise ValueError("Explicit valid packages and capabilities required")
        agent_packages = packages if agent_packages is None else agent_packages
        agent_capabilities = capabilities if agent_capabilities is None else agent_capabilities
        if not set(agent_packages) <= set(packages) or not set(agent_capabilities) <= set(capabilities):
            raise ValueError("Agent grant must be a subset of device policy")
        with self.connect() as c:
            c.execute("INSERT INTO accounts(account_id) VALUES(%s) ON CONFLICT DO NOTHING", (account,))
            prior = one(c, "SELECT * FROM devices WHERE device_id=%s FOR UPDATE", (device_id,))
            if prior and prior["account_id"] != account:
                raise ValueError("Device ID already belongs to another account")
            if not prior:
                c.execute("INSERT INTO devices(device_id,account_id,allowed_packages,capabilities) VALUES(%s,%s,%s,%s)", (device_id, account, packages, capabilities))
            elif set(prior["allowed_packages"]) != set(packages) or set(prior["capabilities"]) != set(capabilities):
                raise ValueError("Existing device policy differs; explicit policy update required")
            principal = str(uuid.uuid4())
            c.execute("INSERT INTO principals(principal_id,account_id) VALUES(%s,%s)", (principal, account))
            c.execute("INSERT INTO grants(principal_id,device_id,capabilities,packages,expires_at_ms) VALUES(%s,%s,%s,%s,%s)", (principal, device_id, agent_capabilities, agent_packages, now_ms()+604800000))
            agent_key = self._new_credential(c, "agent", account, principal=principal)
            code = secret("pair")
            c.execute("INSERT INTO enrollment_codes(code_hash,device_id,expires_at_ms) VALUES(%s,%s,%s)", (sha(code), device_id, now_ms()+300000))
            audit(c, "bootstrap", account=account, principal=principal, device=device_id)
            return {"protocol": PROTOCOL, "account_id": account, "device_id": device_id, "principal_id": principal,
                    "pairing_code": code, "pairing_expires_at_ms": now_ms()+300000, "agent_key": agent_key,
                    "allowed_packages": agent_packages, "capabilities": agent_capabilities}

    def claim(self, body):
        exact(body, {"protocol", "pairing_code", "install_id", "device_name"})
        if body["protocol"] != PROTOCOL or not isinstance(body["device_name"], str) or len(body["device_name"]) > 200:
            fail(422, "invalid_request", "Unsupported protocol or device name")
        uuid_text(body["install_id"])
        with self.connect() as c:
            code = one(c, "SELECT * FROM enrollment_codes WHERE code_hash=%s FOR UPDATE", (token_digest(body["pairing_code"]),))
            if not code or code["consumed"] or code["expires_at_ms"] <= now_ms():
                fail(401, "unauthenticated", "Invalid or consumed enrollment code")
            d = one(c, "SELECT * FROM devices WHERE device_id=%s FOR UPDATE", (code["device_id"],))
            self._close_device_leases(c, d["device_id"], "Device re-enrolled")
            version = d["credential_version"]+1
            c.execute("UPDATE credentials SET revoked=true WHERE device_id=%s", (d["device_id"],))
            c.execute("UPDATE devices SET install_id=%s,name=%s,credential_version=%s,online=false WHERE device_id=%s", (body["install_id"], body["device_name"], version, d["device_id"]))
            c.execute("UPDATE enrollment_codes SET consumed=true WHERE code_hash=%s", (code["code_hash"],))
            token = self._new_credential(c, "device_credential", d["account_id"], device=d["device_id"], version=version, ttl=2592000000)
            audit(c, "device_enrolled", account=d["account_id"], device=d["device_id"])
            return {"protocol": PROTOCOL, "account_id": d["account_id"], "device_id": d["device_id"],
                    "device_credential": token, "credential_expires_at_ms": now_ms()+2592000000}

    def exchange(self, body):
        exact(body, {"protocol", "device_id", "device_credential"})
        if body["protocol"] != PROTOCOL:
            fail(422, "invalid_request", "Unsupported protocol")
        with self.connect() as c:
            actor = self._auth(c, body["device_credential"], "device_credential")
            if actor["device_id"] != body["device_id"]:
                fail(401, "unauthenticated", "Device credential does not match identity")
            d = one(c, "SELECT * FROM devices WHERE device_id=%s", (actor["device_id"],))
            token = self._new_credential(c, "device_access", d["account_id"], device=d["device_id"], parent=actor["credential_id"], version=d["credential_version"], ttl=600000)
            return {"protocol": PROTOCOL, "device_id": d["device_id"], "access_token": token, "expires_at_ms": now_ms()+600000,
                    "policy_version": d["policy_version"], "allowed_packages": d["allowed_packages"], "capabilities": d["capabilities"]}

    def devices(self, token):
        with self.connect() as c:
            a = self._auth(c, token, "agent")
            values = many(c, "SELECT d.device_id,d.name,d.online,d.last_seen_ms,d.generation FROM devices d JOIN grants g USING(device_id) WHERE d.account_id=%s AND g.principal_id=%s AND g.revoked=false AND g.expires_at_ms>%s AND 'device.read'=ANY(g.capabilities)", (a["account_id"], a["principal_id"], now_ms()))
            return {"protocol": PROTOCOL, "devices": values}

    def capabilities(self, token, device_id):
        with self.connect() as c:
            a = self._auth(c, token, "agent");d,g = self._grant(c, a, device_id, "device.read")
            commands = [n for n in d["commands"] if n in NAMES and capability(n) in g["capabilities"] and capability(n) in d["capabilities"]]
            return {"protocol": PROTOCOL, "device_id": device_id, "commands": commands, "permissions": d["permissions"],
                    "online": d["online"] and d["last_seen_ms"] > now_ms()-75000,
                    "allowed_packages": sorted(set(g["packages"]) & set(d["allowed_packages"])),
                    "capabilities": sorted(set(g["capabilities"]) & set(d["capabilities"]))}

    def acquire(self, token, device_id, body):
        exact(body, {"job_id", "target_package", "ttl_ms"});identifier(body["job_id"])
        if not isinstance(body["target_package"], str) or not PACKAGE.fullmatch(body["target_package"]):
            fail(422, "invalid_request", "Invalid target package")
        ttl = body["ttl_ms"]
        if isinstance(ttl,bool) or not isinstance(ttl,int) or not 1000<=ttl<=90000:
            fail(422, "invalid_request", "Lease lifetime must be 1..90 seconds")
        with self.connect() as c:
            a = self._auth(c, token, "agent")
            d = one(c, "SELECT * FROM devices WHERE device_id=%s FOR UPDATE", (device_id,))
            d,g = self._grant(c, a, device_id)
            if d.get("control_paused") or d["permissions"].get("control_paused") is True:fail(409,"control_paused","Remote control is paused")
            caps = set(g["capabilities"]) & set(d["capabilities"])
            if not caps & {"screen.read","ui.control","rules.manage"} or body["target_package"] not in set(g["packages"]) & set(d["allowed_packages"]):
                fail(403, "forbidden", "No control or observation grant for this application")
            if not d["online"] or d["last_seen_ms"] <= now_ms()-75000:
                fail(503, "device_offline", "Device is offline")
            active = one(c, "SELECT * FROM leases WHERE device_id=%s AND closed=false AND expires_at_ms>%s", (device_id, now_ms()))
            if active:
                fail(409, "lease_conflict", "Device already has a control owner")
            self._close_device_leases(c, device_id, "Lease expired")
            fence = d["fence"]+1;identity = str(uuid.uuid4())
            c.execute("UPDATE devices SET fence=%s WHERE device_id=%s", (fence, device_id))
            c.execute("INSERT INTO leases(lease_id,device_id,principal_id,job_id,target_package,fence,expires_at_ms,policy_version,packages,capabilities) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (identity,device_id,a["principal_id"],body["job_id"],body["target_package"],fence,now_ms()+ttl,d["policy_version"],[body["target_package"]],sorted(caps)))
            audit(c, "lease_acquired", account=a["account_id"], principal=a["principal_id"], device=device_id, detail={"lease_id":identity,"fence":fence})
            return lease_json(one(c,"SELECT * FROM leases WHERE lease_id=%s",(identity,)))

    def _lease(self, c, actor, device_id, identity, *, live=True):
        row = one(c, "SELECT * FROM leases WHERE lease_id=%s AND device_id=%s AND principal_id=%s", (identity,device_id,actor["principal_id"]))
        if not row:
            fail(404,"not_found","Lease not found")
        if live and (row["closed"] or row["expires_at_ms"]<=now_ms()):
            fail(409,"stale_fence","Control lease is no longer active")
        return row

    def renew(self, token, device_id, identity, body):
        exact(body,{"ttl_ms"});ttl=body["ttl_ms"]
        if isinstance(ttl,bool) or not isinstance(ttl,int) or not 1000<=ttl<=90000:
            fail(422,"invalid_request","Invalid lease lifetime")
        with self.connect() as c:
            a=self._auth(c,token,"agent");one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device_id,));d,g=self._grant(c,a,device_id)
            lease=self._lease(c,a,device_id,identity)
            if not d["online"] or lease["policy_version"]!=d["policy_version"] or lease["target_package"] not in g["packages"]:
                fail(409,"policy_changed","Lease can no longer be renewed")
            c.execute("UPDATE leases SET expires_at_ms=%s WHERE lease_id=%s",(now_ms()+ttl,identity))
            return lease_json(one(c,"SELECT * FROM leases WHERE lease_id=%s",(identity,)))

    def _close_lease(self,c,lease,reason):
        c.execute("UPDATE leases SET closed=true WHERE lease_id=%s",(lease["lease_id"],))
        rows=many(c,"SELECT * FROM commands WHERE lease_id=%s AND NOT(execution_status=ANY(%s)) FOR UPDATE",(lease["lease_id"],list(TERMINAL)))
        for cmd in rows:
            state="cancelled" if cmd["delivery_status"]=="queued" else "unknown"
            c.execute("UPDATE commands SET execution_status=%s,error=%s WHERE device_id=%s AND command_id=%s",(state,Jsonb({"code":"effect_unknown" if state=="unknown" else "cancelled","message":reason,"retryable":False}),cmd["device_id"],cmd["command_id"]))

    def _close_device_leases(self,c,device_id,reason):
        for lease in many(c,"SELECT * FROM leases WHERE device_id=%s AND closed=false FOR UPDATE",(device_id,)):
            self._close_lease(c,lease,reason)

    def release(self,token,device_id,identity):
        with self.connect() as c:
            a=self._auth(c,token,"agent");one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device_id,));self._grant(c,a,device_id)
            lease=self._lease(c,a,device_id,identity,live=False);self._close_lease(c,lease,"Control lease released")
            return {"session_id":identity,"fence":lease["fence"],"closed":True}

    def submit(self,token,device_id,body):
        validate_command(body,device_id);digest=sha(canonical(body))
        with self.connect() as c:
            a=self._auth(c,token,"agent");one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device_id,));d,g=self._grant(c,a,device_id,capability(body["name"]))
            if d.get("control_paused") or d["permissions"].get("control_paused") is True:fail(409,"control_paused","Remote control is paused")
            old=one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s",(device_id,body["command_id"]))
            if old:
                if old["principal_id"]!=a["principal_id"]:fail(404,"not_found","Command not found")
                self._command_access(c,a,old)
                if old["payload_hash"]!=digest:fail(409,"command_conflict","Command ID was reused with different content")
                return receipt(old)
            if body["expires_at_ms"]<=now_ms():fail(422,"expired","Command already expired")
            lease=self._lease(c,a,device_id,body["session_id"])
            if not d["online"] or d["last_seen_ms"]<=now_ms()-75000:fail(503,"device_offline","Device is offline")
            if body["name"] not in d["commands"]:fail(422,"unsupported","Device does not implement this command")
            if capability(body["name"]) not in lease["capabilities"] or lease["target_package"] not in g["packages"] or lease["policy_version"]!=d["policy_version"]:
                fail(403,"forbidden","Command exceeds the current lease or policy")
            target=body["parameters"].get("package",body["preconditions"].get("foreground_package",lease["target_package"]))
            if target!=lease["target_package"]:fail(403,"forbidden","Command targets another application")
            c.execute("INSERT INTO commands(device_id,command_id,principal_id,lease_id,fence,payload,payload_hash,expires_at_ms,created_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                      (device_id,body["command_id"],a["principal_id"],lease["lease_id"],lease["fence"],Jsonb(body),digest,body["expires_at_ms"],now_ms()))
            audit(c,"command_accepted",account=a["account_id"],principal=a["principal_id"],device=device_id,detail={"command_id":body["command_id"],"name":body["name"]})
            return receipt(one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s",(device_id,body["command_id"])))

    def _command_access(self,c,actor,row):
        d,g=self._grant(c,actor,row["device_id"],capability(row["payload"]["name"]))
        lease=one(c,"SELECT target_package FROM leases WHERE lease_id=%s",(row["lease_id"],))
        if not lease or lease["target_package"] not in set(g["packages"]) & set(d["allowed_packages"]):
            fail(403,"forbidden","Historical command application is outside the current grant")

    def get_command(self,token,device_id,identity):
        with self.connect() as c:
            a=self._auth(c,token,"agent");self._grant(c,a,device_id)
            row=one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s AND principal_id=%s",(device_id,identity,a["principal_id"]))
            if not row:fail(404,"not_found","Command not found")
            self._command_access(c,a,row)
            return receipt(row)

    def cancel(self,token,device_id,identity):
        with self.connect() as c:
            a=self._auth(c,token,"agent");self._grant(c,a,device_id)
            row=one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s AND principal_id=%s FOR UPDATE",(device_id,identity,a["principal_id"]))
            if not row:fail(404,"not_found","Command not found")
            self._command_access(c,a,row)
            if row["execution_status"] not in TERMINAL:
                state="cancelled" if row["delivery_status"]=="queued" else "unknown"
                c.execute("UPDATE commands SET execution_status=%s,error=%s WHERE device_id=%s AND command_id=%s",(state,Jsonb({"code":"cancelled" if state=="cancelled" else "effect_unknown","message":"Cancellation requested; submitted effect may already exist","retryable":False}),device_id,identity))
            return receipt(one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s",(device_id,identity)))

    def connect_device(self,token):
        with self.connect() as c:
            a=self._auth(c,token,"device_access");d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(a["device_id"],))
            self._close_device_leases(c,d["device_id"],"Device connection changed")
            d=one(c,"UPDATE devices SET generation=generation+1,online=false,last_seen_ms=%s WHERE device_id=%s RETURNING *",(now_ms(),d["device_id"]))
            return a,{"type":"hello","protocol":PROTOCOL,"device_id":d["device_id"],"connection_generation":d["generation"],"server_time_ms":now_ms(),"policy_version":d["policy_version"]}

    def _connection(self,c,token,generation,*,touch=False):
        a=self._auth(c,token,"device_access");d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(a["device_id"],))
        if d["generation"]!=generation:fail(409,"stale_connection","A newer device connection exists")
        if touch:c.execute("UPDATE devices SET last_seen_ms=%s WHERE device_id=%s",(now_ms(),d["device_id"]))
        return a,d

    def connection_live(self,token,generation):
        with self.connect() as c:
            return self._connection(c,token,generation)[1]

    def touch_connection(self,token,generation):
        with self.connect() as c:self._connection(c,token,generation,touch=True)

    def disconnect(self,device_id,generation):
        with self.connect() as c:
            d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device_id,))
            if d and d["generation"]==generation:
                c.execute("UPDATE devices SET online=false WHERE device_id=%s",(device_id,));self._close_device_leases(c,device_id,"Device disconnected")

    def set_capabilities(self,token,generation,body):
        exact(body,{"type","protocol","commands","permissions","install_id","execution_epoch"})
        if body["protocol"]!=PROTOCOL or not isinstance(body["commands"],list) or any(n not in NAMES for n in body["commands"]) or not isinstance(body["permissions"],dict) or not isinstance(body["execution_epoch"],int) or isinstance(body["execution_epoch"],bool) or body["execution_epoch"]<1:
            fail(422,"invalid_request","Invalid device capabilities")
        with self.connect() as c:
            a,d=self._connection(c,token,generation,touch=True)
            if body["install_id"]!=d["install_id"]:fail(401,"unauthenticated","Installation identity mismatch")
            c.execute("UPDATE devices SET online=true,commands=%s,permissions=%s,execution_epoch=%s WHERE device_id=%s",(Jsonb(body["commands"]),Jsonb(body["permissions"]),body["execution_epoch"],d["device_id"]))

    def next_commands(self,token,generation):
        with self.connect() as c:
            actor,d=self._connection(c,token,generation)
            values=[]
            for row in many(c,"SELECT * FROM commands WHERE device_id=%s AND delivery_status='queued' AND execution_status='accepted' ORDER BY created_at_ms LIMIT 4 FOR UPDATE",(d["device_id"],)):
                lease=one(c,"SELECT * FROM leases WHERE lease_id=%s",(row["lease_id"],))
                grant=one(c,"SELECT * FROM grants WHERE principal_id=%s AND device_id=%s",(row["principal_id"],d["device_id"]))
                valid=lease and not lease["closed"] and lease["expires_at_ms"]>now_ms() and lease["policy_version"]==d["policy_version"] and grant and not grant["revoked"] and grant["expires_at_ms"]>now_ms() and capability(row["payload"]["name"]) in grant["capabilities"] and lease["target_package"] in grant["packages"]
                if row["expires_at_ms"]<=now_ms() or not valid:
                    state="expired" if row["expires_at_ms"]<=now_ms() else "cancelled"
                    c.execute("UPDATE commands SET execution_status=%s,error=%s WHERE device_id=%s AND command_id=%s",(state,Jsonb({"code":state,"message":"Command expired or authorization changed","retryable":False}),d["device_id"],row["command_id"]))
                    continue
                # Only one outstanding primitive per device. Let its receipt settle before the next.
                busy=one(c,"SELECT 1 FROM commands WHERE device_id=%s AND delivery_status IN ('sent','acknowledged') AND NOT(execution_status=ANY(%s)) LIMIT 1",(d["device_id"],list(TERMINAL)))
                if busy:break
                c.execute("UPDATE commands SET delivery_status='sent',generation=%s WHERE device_id=%s AND command_id=%s",(generation,d["device_id"],row["command_id"]))
                values.append({"type":"command","protocol":PROTOCOL,"connection_generation":generation,"lease":lease_json(lease),"command":row["payload"]})
                break
            return values

    def revoked_leases(self,token,generation):
        with self.connect() as c:
            _,d=self._connection(c,token,generation)
            expired=many(c,"SELECT * FROM leases WHERE device_id=%s AND closed=false AND expires_at_ms<=%s FOR UPDATE",(d["device_id"],now_ms()))
            for lease in expired:self._close_lease(c,lease,"Lease expired")
            return many(c,"SELECT lease_id,fence FROM leases WHERE device_id=%s AND closed=true ORDER BY fence DESC LIMIT 16",(d["device_id"],))

    def put_receipt(self,token,generation,body):
        exact(body,{"type","protocol","connection_generation","command_id","session_id","fence","receipt_seq","execution_status","result","error","device_time_ms"})
        if body["protocol"]!=PROTOCOL or body["connection_generation"]!=generation or body["execution_status"] not in STATES or not isinstance(body["result"],dict) or isinstance(body["receipt_seq"],bool) or not isinstance(body["receipt_seq"],int) or body["receipt_seq"]<1:
            fail(422,"invalid_request","Invalid execution receipt")
        uuid_text(body["command_id"]);uuid_text(body["session_id"])
        if any(isinstance(body[key],bool) or not isinstance(body[key],int) or body[key]<1 for key in ("connection_generation","fence","device_time_ms")):
            fail(422,"invalid_request","Invalid execution receipt identity")
        if body["error"] is not None:
            exact(body["error"],{"code","message","retryable"})
            if not isinstance(body["error"]["code"],str) or not isinstance(body["error"]["message"],str) or body["error"]["retryable"] is not False:fail(422,"invalid_request","Invalid receipt error")
        with self.connect() as c:
            a,d=self._connection(c,token,generation,touch=True)
            row=one(c,"SELECT * FROM commands WHERE device_id=%s AND command_id=%s FOR UPDATE",(d["device_id"],body["command_id"]))
            if not row or row["generation"]!=generation or row["lease_id"]!=body["session_id"] or row["fence"]!=body["fence"]:fail(409,"stale_fence","Receipt does not match submitted command")
            old=one(c,"SELECT payload FROM command_receipts WHERE device_id=%s AND command_id=%s AND receipt_seq=%s",(d["device_id"],row["command_id"],body["receipt_seq"]))
            if old:
                if canonical(old["payload"])!=canonical(body):fail(409,"receipt_conflict","Receipt sequence was reused")
                return
            if row["execution_status"] in TERMINAL or body["receipt_seq"]<=row["receipt_seq"]:return
            ranks={"accepted":0,"prepared":1,"dispatched":2}
            if body["execution_status"] not in TERMINAL and ranks[body["execution_status"]]<ranks.get(row["execution_status"],0):
                fail(409,"receipt_conflict","Execution state cannot move backwards")
            c.execute("INSERT INTO command_receipts(device_id,command_id,receipt_seq,payload) VALUES(%s,%s,%s,%s)",(d["device_id"],row["command_id"],body["receipt_seq"],Jsonb(body)))
            c.execute("UPDATE commands SET delivery_status='acknowledged',execution_status=%s,receipt_seq=%s,result=%s,error=%s WHERE device_id=%s AND command_id=%s",(body["execution_status"],body["receipt_seq"],Jsonb(body["result"]),Jsonb(body["error"]) if body["error"] is not None else None,d["device_id"],row["command_id"]))

    def put_events(self,token,generation,body):
        exact(body,{"type","protocol","install_id","events"})
        if body["protocol"]!=PROTOCOL or not isinstance(body["events"],list) or len(body["events"])>64:fail(422,"invalid_request","Invalid event batch")
        with self.connect() as c:
            a,d=self._connection(c,token,generation,touch=True)
            if body["install_id"]!=d["install_id"]:fail(401,"unauthenticated","Installation identity mismatch")
            for event in body["events"]:
                exact(event,{"event_id","local_seq","raw"});uuid_text(event["event_id"])
                if isinstance(event["local_seq"],bool) or not isinstance(event["local_seq"],int) or event["local_seq"]<1 or not isinstance(event["raw"],dict):fail(422,"invalid_request","Invalid event sequence")
                raw=event["raw"]
                if raw.get("package") and raw["package"] not in d["allowed_packages"]:fail(403,"forbidden","Event application is outside device policy")
                digest=sha(canonical(event))
                prior=one(c,"SELECT * FROM device_events WHERE device_id=%s AND (event_id=%s OR (install_id=%s AND local_seq=%s))",(d["device_id"],event["event_id"],d["install_id"],event["local_seq"]))
                if prior:
                    if prior["payload_hash"]!=digest:fail(409,"event_conflict","Event ID or sequence was reused")
                else:c.execute("INSERT INTO device_events(device_id,account_id,install_id,event_id,local_seq,raw,payload_hash,received_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",(d["device_id"],d["account_id"],d["install_id"],event["event_id"],event["local_seq"],Jsonb(raw),digest,now_ms()))
            c.execute("INSERT INTO event_watermarks(device_id,install_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(d["device_id"],d["install_id"]))
            mark=one(c,"SELECT * FROM event_watermarks WHERE device_id=%s AND install_id=%s FOR UPDATE",(d["device_id"],d["install_id"]))["acked_seq"]
            for event in many(c,"SELECT local_seq FROM device_events WHERE device_id=%s AND install_id=%s AND local_seq>%s ORDER BY local_seq",(d["device_id"],d["install_id"],mark)):
                if event["local_seq"]!=mark+1:break
                mark=event["local_seq"]
            c.execute("UPDATE event_watermarks SET acked_seq=%s WHERE device_id=%s AND install_id=%s",(mark,d["device_id"],d["install_id"]))
            return {"type":"events_ack","protocol":PROTOCOL,"install_id":d["install_id"],"acked_seq":mark}

    def events(self,token,device_id,cursor):
        with self.connect() as c:
            a=self._auth(c,token,"agent");d,g=self._grant(c,a,device_id,"events.read")
            key=one(c,"SELECT value FROM server_secrets WHERE name='cursor'")["value"]
            offset=decode_cursor(key,cursor,a["account_id"],a["principal_id"],device_id)
            values=many(c,"SELECT * FROM device_events WHERE device_id=%s AND cursor_id>%s ORDER BY cursor_id LIMIT 200",(device_id,offset))
            allowed=set(g["packages"]) & set(d["allowed_packages"])
            visible=[{k:r[k] for k in ("event_id","install_id","local_seq","raw","received_at_ms")} for r in values if not r["raw"].get("package") or r["raw"]["package"] in allowed]
            next_offset=values[-1]["cursor_id"] if values else offset
            return {"events":visible,"next_cursor":encode_cursor(key,a["account_id"],a["principal_id"],device_id,next_offset),"gap":False}

    def put_artifact(self,token,frame_id,expected_sha,package,data):
        uuid_text(frame_id)
        if not isinstance(package,str) or not PACKAGE.fullmatch(package) or not isinstance(expected_sha,str) or len(expected_sha)!=64 or sha(data)!=expected_sha:
            fail(422,"invalid_artifact","Artifact metadata/hash mismatch")
        width,height=png_dimensions(data)
        with self.connect() as c:
            a=self._auth(c,token,"device_access");d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(a["device_id"],))
            if package not in d["allowed_packages"]:fail(403,"forbidden","Artifact application is outside device policy")
            old=one(c,"SELECT * FROM artifacts WHERE device_id=%s AND frame_id=%s",(d["device_id"],frame_id))
            if old:
                if old["sha256"]!=expected_sha or old["package"]!=package:fail(409,"artifact_conflict","Frame ID was reused")
                return {k:old[k] for k in ("artifact_id","sha256","width","height")}
            identity=str(uuid.uuid4());path=self.artifacts/(identity+".png")
            with path.open("xb") as out:out.write(data)
            c.execute("INSERT INTO artifacts(artifact_id,device_id,account_id,frame_id,package,sha256,width,height,bytes,created_at_ms,expires_at_ms,path) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(identity,d["device_id"],d["account_id"],frame_id,package,expected_sha,width,height,len(data),now_ms(),now_ms()+86400000,str(path)))
            return {"artifact_id":identity,"sha256":expected_sha,"width":width,"height":height}

    def get_artifact(self,token,device_id,identity):
        with self.connect() as c:
            a=self._auth(c,token,"agent");d,g=self._grant(c,a,device_id,"screen.read")
            row=one(c,"SELECT * FROM artifacts WHERE artifact_id=%s AND device_id=%s AND expires_at_ms>%s",(identity,device_id,now_ms()))
            if not row:fail(404,"not_found","Artifact not found")
            if row["package"] not in set(g["packages"]) & set(d["allowed_packages"]):fail(403,"forbidden","Artifact application is outside grant")
            path=Path(row["path"]).resolve()
            if path.parent!=self.artifacts or not path.is_file():fail(404,"not_found","Artifact no longer available")
            return path

    def revoke(self,*,principal=None,device=None):
        if not principal and not device:raise ValueError("Specify principal or device")
        with self.connect() as c:
            # All policy/lease writers lock device rows first. This avoids grant-update/revoke
            # acquiring grant and lease rows in the opposite order under concurrent admin calls.
            ids={device} if device else set()
            if principal:
                ids.update(r["device_id"] for r in many(c,"SELECT device_id FROM grants WHERE principal_id=%s",(principal,)))
            if ids:many(c,"SELECT device_id FROM devices WHERE device_id=ANY(%s) ORDER BY device_id FOR UPDATE",(sorted(ids),))
            if principal:
                c.execute("UPDATE principals SET disabled=true WHERE principal_id=%s",(principal,));c.execute("UPDATE credentials SET revoked=true WHERE principal_id=%s",(principal,));c.execute("UPDATE grants SET revoked=true WHERE principal_id=%s",(principal,))
                for lease in many(c,"SELECT * FROM leases WHERE principal_id=%s AND closed=false FOR UPDATE",(principal,)):self._close_lease(c,lease,"Agent authorization revoked")
            if device:
                d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device,))
                if not d:raise ValueError("Unknown device")
                c.execute("UPDATE credentials SET revoked=true WHERE device_id=%s",(device,));c.execute("UPDATE devices SET credential_version=credential_version+1,policy_version=policy_version+1 WHERE device_id=%s",(device,));self._close_device_leases(c,device,"Device authorization revoked")

    def update_grant(self,principal,device,packages,capabilities):
        if not set(capabilities)<=CAPABILITIES or any(not PACKAGE.fullmatch(p) for p in packages):raise ValueError("Invalid grant policy")
        with self.connect() as c:
            d=one(c,"SELECT * FROM devices WHERE device_id=%s FOR UPDATE",(device,))
            p=one(c,"SELECT * FROM principals WHERE principal_id=%s",(principal,))
            g=one(c,"SELECT * FROM grants WHERE principal_id=%s AND device_id=%s",(principal,device))
            if not d or not p or not g or p["account_id"]!=d["account_id"]:raise ValueError("Unknown principal/device grant")
            if not set(packages)<=set(d["allowed_packages"]) or not set(capabilities)<=set(d["capabilities"]):raise ValueError("Grant exceeds device policy")
            for lease in many(c,"SELECT * FROM leases WHERE device_id=%s AND principal_id=%s AND closed=false FOR UPDATE",(device,principal)):
                self._close_lease(c,lease,"Agent grant changed")
            c.execute("UPDATE grants SET packages=%s,capabilities=%s WHERE device_id=%s AND principal_id=%s",(packages,capabilities,device,principal))
            audit(c,"grant_updated",account=d["account_id"],principal=principal,device=device,detail={"capabilities":capabilities,"packages":packages})

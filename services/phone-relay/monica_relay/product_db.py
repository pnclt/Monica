"""Product identities and console persistence; business authorization stays in Database."""
from __future__ import annotations
import hmac
import json
from pathlib import Path
import secrets
import time
import unicodedata
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
import psycopg
from psycopg.types.json import Jsonb

from .auth_v2 import (PROTOCOL, REQUEST, REGISTER, TrustedCredential, OwnerCredential,
                      b64, digest, fingerprint, public_key, unb64, verify)
from .core import CAPABILITIES, PACKAGE, canonical, exact, fail, now_ms, sha, uuid_text
from .db import one, many, audit, receipt, lease_json

FOREVER=253402300799000
PASSWORDS=PasswordHasher(time_cost=3,memory_cost=65536,parallelism=2,hash_len=32,salt_len=16)
DUMMY=PASSWORDS.hash("unusable-dummy-password-"+secrets.token_hex(16))


def valid_password(value):
    if not isinstance(value,str) or not 10<=len(value)<=128:fail(422,"invalid_password","Password must contain 10 to 128 characters")
    return value


def username(value):
    if not isinstance(value,str) or not 3<=len(value.strip())<=80:fail(422,"invalid_request","Username must contain 3 to 80 characters")
    return unicodedata.normalize("NFKC",value.strip()).casefold()


class ProductStore:
    def __init__(self,db,keys,base_url):
        self.db,self.keys,self.base_url=db,keys,base_url

    def initialize(self,account=None,*,reissue=False):
        with self.db.connect() as c:
            known=many(c,"SELECT account_id FROM accounts ORDER BY account_id")
            selected=one(c,"SELECT value FROM product_settings WHERE name='owner_account'")
            account=account or (selected["value"] if selected else known[0]["account_id"] if len(known)==1 else "owner" if not known else None)
            if not account:raise ValueError("Choose an existing owner account explicitly")
            from .core import identifier
            identifier(account)
            c.execute("INSERT INTO accounts(account_id) VALUES(%s) ON CONFLICT DO NOTHING",(account,))
            one(c,"SELECT account_id FROM accounts WHERE account_id=%s FOR UPDATE",(account,))
            if not reissue and one(c,"SELECT 1 FROM console_users WHERE account_id=%s",(account,)):
                return {"initialized":True,"no_op":True,"setup_required":self.setup_required(),"account_id":account,"server_key_id":self.keys.key_id,"public_base_url":self.base_url}
            c.execute("INSERT INTO product_settings(name,value) VALUES('owner_account',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(account,))
            token="setup_"+secrets.token_urlsafe(32);expiry=now_ms()+86400000
            c.execute("UPDATE console_setup SET consumed=true WHERE account_id=%s",(account,))
            c.execute("INSERT INTO console_setup(token_hash,account_id,expires_at_ms) VALUES(%s,%s,%s)",(sha(token),account,expiry))
            if reissue:c.execute("UPDATE console_sessions SET revoked=true WHERE user_id IN(SELECT user_id FROM console_users WHERE account_id=%s)",(account,))
            return {"setup_token":token,"setup_url":self.base_url+"/#setup="+token,"expires_at_ms":expiry,
                    "account_id":account,"server_key_id":self.keys.key_id,"public_base_url":self.base_url}

    def nonce(self,c,identity,jti,expiry):
        c.execute("DELETE FROM product_nonces WHERE expires_at_ms<%s",(now_ms(),))
        try:c.execute("INSERT INTO product_nonces(identity_id,jti,expires_at_ms) VALUES(%s,%s,%s)",(identity,jti,(expiry+5)*1000))
        except psycopg.errors.UniqueViolation:fail(401,"replay","Signed request nonce was already consumed")

    def identity(self,identity):
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM product_identities WHERE identity_id=%s",(identity,))
            if not row:fail(401,"unauthenticated","Unknown RSA identity")
            return row

    def authenticate(self,compact,method,path,raw,on_verified=None):
        from .auth_v2 import peek
        header,_=peek(compact);identity=header.get("kid")
        if not isinstance(identity,str):fail(401,"invalid_signature","Missing RSA identity")
        row=self.identity(identity)
        claims=verify(compact,public_key(row["public_key"]),"monica-request+jwt",identity,REQUEST,issuer=identity,audience=self.keys.key_id)
        if claims["sub"]!=identity or claims["htm"]!=method or claims["htu"]!=path or claims["body_sha256"]!=digest(raw):
            fail(401,"invalid_signature","Request bytes or target do not match signature")
        if on_verified:on_verified(identity,claims["jti"])
        with self.db.connect() as c:
            actor=self.db._auth(c,TrustedCredential(identity),"agent" if row["role"]=="agent" else "device_access")
            self.nonce(c,identity,claims["jti"],claims["exp"])
            c.execute("UPDATE product_identities SET last_seen_ms=%s WHERE identity_id=%s",(now_ms(),identity))
        return TrustedCredential(identity),row,claims

    def register(self,body,on_verified=None):
        exact(body,{"protocol","registration_b64","invitation_ciphertext","proof"})
        if body["protocol"]!=PROTOCOL:fail(422,"invalid_request","Unsupported registration protocol")
        from .core import strict_json
        raw=unb64(body["registration_b64"],16384);registration=strict_json(raw,16384)
        exact(registration,{"role","name","public_key","install_id"})
        if registration["role"] not in {"device","agent"} or not isinstance(registration["name"],str) or not 1<=len(registration["name"])<=100:
            fail(422,"invalid_request","Invalid registration role/name")
        uuid_text(registration["install_id"])
        key=public_key(registration["public_key"]);fp=fingerprint(key);ciphertext=unb64(body["invitation_ciphertext"],1024)
        claims=verify(body["proof"],key,"monica-register+jwt",fp,REGISTER,issuer=fp,audience=self.keys.key_id)
        if claims["sub"]!=fp or claims["body_sha256"]!=digest(raw) or claims["invitation_sha256"]!=digest(ciphertext):
            fail(401,"invalid_signature","Registration bytes do not match proof")
        if on_verified:on_verified(fp,claims["jti"])
        invitation=self.keys.decrypt_invitation(ciphertext)
        if invitation["registration_sha256"]!=digest(raw) or not isinstance(invitation["token"],str) or len(invitation["token"])>200:
            fail(401,"invalid_invitation","Invitation binding mismatch")
        with self.db.connect() as c:
            self.nonce(c,"registration:"+fp,claims["jti"],claims["exp"])
            inv=one(c,"SELECT * FROM product_invitations WHERE token_hash=%s FOR UPDATE",(sha(invitation["token"]),))
            if not inv or inv["role"]!=registration["role"]:fail(401,"invalid_invitation","Invitation is invalid")
            if inv["consumed_identity"]:
                old=one(c,"SELECT * FROM product_identities WHERE identity_id=%s",(inv["consumed_identity"],))
                if not old or old["revoked"] or old["key_fingerprint"]!=fp or inv["registration_sha256"]!=digest(raw):
                    fail(401,"invalid_invitation","Invitation was consumed or identity revoked")
                return inv["registration_result"]
            if inv["expires_at_ms"]<=now_ms():fail(401,"invalid_invitation","Invitation expired")
            identity=str(uuid.uuid4());device=None;principal=None;version=None;packages=set();caps=set()
            if inv["role"]=="device":
                device="phone-"+uuid.uuid4().hex;version=1
                packages=set(inv["scope"]["allowed_packages"]);caps=set(CAPABILITIES)
                c.execute("INSERT INTO devices(device_id,account_id,name,install_id,allowed_packages,capabilities) VALUES(%s,%s,%s,%s,%s,%s)",(device,inv["account_id"],inv["name"],registration["install_id"],sorted(packages),sorted(caps)))
            else:
                principal=str(uuid.uuid4())
                c.execute("INSERT INTO principals(principal_id,account_id) VALUES(%s,%s)",(principal,inv["account_id"]))
                for grant in inv["scope"]["grants"]:
                    d=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(grant["device_id"],inv["account_id"]))
                    if not d:fail(403,"forbidden","Invited device is unavailable")
                    allowed=sorted(set(grant["packages"])&set(d["allowed_packages"]));allowed_caps=sorted(set(grant["capabilities"])&set(d["capabilities"]))
                    c.execute("INSERT INTO grants(principal_id,device_id,packages,capabilities,expires_at_ms) VALUES(%s,%s,%s,%s,%s)",(principal,d["device_id"],allowed,allowed_caps,FOREVER))
                    packages.update(allowed);caps.update(allowed_caps)
            c.execute("INSERT INTO product_identities(identity_id,account_id,role,name,public_key,key_fingerprint,install_id,device_id,principal_id,credential_version,created_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(identity,inv["account_id"],inv["role"],inv["name"],registration["public_key"],fp,registration["install_id"],device,principal,version,now_ms()))
            if inv['role']=='agent':c.execute('UPDATE product_identities SET role_prompt=%s WHERE identity_id=%s',(inv['scope'].get('role_prompt',''),identity))
            result={"protocol":PROTOCOL,"identity_id":identity,"role":inv["role"],"account_id":inv["account_id"],"device_id":device,
                    "allowed_packages":sorted(packages),"capabilities":sorted(caps),"server_key_id":self.keys.key_id,"server_time_ms":now_ms()}
            c.execute("UPDATE product_invitations SET consumed_identity=%s,registration_sha256=%s,registration_result=%s WHERE invitation_id=%s",(identity,digest(raw),Jsonb(result),inv["invitation_id"]))
            audit(c,"rsa_registered",account=inv["account_id"],principal=principal,device=device)
            return result

    def setup_required(self):
        with self.db.connect() as c:return not bool(one(c,"SELECT 1 FROM console_users LIMIT 1")) or bool(one(c,"SELECT 1 FROM console_setup WHERE consumed=false LIMIT 1"))

    def _new_session(self,c,user):
        token="session_"+secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
        c.execute("INSERT INTO console_sessions(session_hash,user_id,csrf_hash,csrf_token,expires_at_ms) VALUES(%s,%s,%s,%s,%s)",(sha(token),user["user_id"],sha(csrf),csrf,now_ms()+43200000))
        return token,{"user":{"username":user["display_username"]},"csrf_token":csrf}

    def setup(self,body):
        exact(body,{"setup_token","username","password"});normalized=username(body["username"]);hashed=PASSWORDS.hash(valid_password(body["password"]))
        if not isinstance(body["setup_token"],str) or len(body["setup_token"])>200:fail(401,"invalid_setup","Setup token invalid")
        with self.db.connect() as c:
            setup=one(c,"SELECT * FROM console_setup WHERE token_hash=%s",(sha(body["setup_token"]),))
            if not setup or setup["consumed"] or setup["expires_at_ms"]<=now_ms():fail(401,"invalid_setup","Setup token invalid or expired")
            one(c,"SELECT * FROM accounts WHERE account_id=%s FOR UPDATE",(setup["account_id"],))
            setup=one(c,"SELECT * FROM console_setup WHERE token_hash=%s FOR UPDATE",(sha(body["setup_token"]),))
            if not setup or setup["consumed"] or setup["expires_at_ms"]<=now_ms():fail(401,"invalid_setup","Setup token invalid or expired")
            user=one(c,"SELECT * FROM console_users WHERE account_id=%s",(setup["account_id"],))
            conflict=one(c,"SELECT * FROM console_users WHERE username=%s",(normalized,))
            if conflict and (not user or conflict["user_id"]!=user["user_id"]):fail(422,"invalid_request","Username cannot be used")
            if user:
                c.execute("UPDATE console_users SET username=%s,display_username=%s,password_hash=%s WHERE user_id=%s",(normalized,body["username"].strip(),hashed,user["user_id"]))
                c.execute("UPDATE console_sessions SET revoked=true WHERE user_id=%s",(user["user_id"],))
                user={**user,"display_username":body["username"].strip()}
            else:
                identity=str(uuid.uuid4());principal=str(uuid.uuid4())
                c.execute("INSERT INTO principals(principal_id,account_id) VALUES(%s,%s)",(principal,setup["account_id"]))
                c.execute("INSERT INTO console_users(user_id,account_id,username,display_username,password_hash,created_at_ms,principal_id) VALUES(%s,%s,%s,%s,%s,%s,%s)",(identity,setup["account_id"],normalized,body["username"].strip(),hashed,now_ms(),principal))
                user=one(c,"SELECT * FROM console_users WHERE user_id=%s",(identity,))
            c.execute("UPDATE console_setup SET consumed=true WHERE account_id=%s",(setup["account_id"],))
            return self._new_session(c,user)

    def login(self,body):
        exact(body,{"username","password"})
        if not isinstance(body["username"],str) or not isinstance(body["password"],str) or len(body["password"])>128:fail(401,"invalid_login","Username or password incorrect")
        normalized=unicodedata.normalize("NFKC",body["username"].strip()).casefold()
        with self.db.connect() as c:
            user=one(c,"SELECT * FROM console_users WHERE username=%s",(normalized,))
            if user:
                one(c,"SELECT account_id FROM accounts WHERE account_id=%s FOR UPDATE",(user["account_id"],))
                user=one(c,"SELECT * FROM console_users WHERE username=%s",(normalized,))
            try:valid=PASSWORDS.verify(user["password_hash"] if user else DUMMY,body["password"])
            except (VerificationError,InvalidHashError):valid=False
            if not user or not valid:fail(401,"invalid_login","Username or password incorrect")
            if one(c,"SELECT 1 FROM console_setup WHERE account_id=%s AND consumed=false LIMIT 1",(user["account_id"],)):
                fail(401,"invalid_login","Username or password incorrect")
            return self._new_session(c,user)

    def session(self,token,csrf=None):
        if not isinstance(token,str) or len(token)>200:fail(401,"unauthenticated","Login required")
        with self.db.connect() as c:
            user=one(c,"SELECT u.*,s.csrf_hash,s.csrf_token,s.session_hash FROM console_sessions s JOIN console_users u USING(user_id) WHERE session_hash=%s AND revoked=false AND expires_at_ms>%s",(sha(token),now_ms()))
            if not user:fail(401,"unauthenticated","Login required")
            if csrf is not None and (not isinstance(csrf,str) or not hmac.compare_digest(sha(csrf),user["csrf_hash"])):fail(403,"csrf_required","CSRF token required")
            return user

    def password(self,user,body):
        exact(body,{"current_password","new_password"})
        try:valid=PASSWORDS.verify(user["password_hash"],body["current_password"])
        except (VerificationError,InvalidHashError,TypeError):valid=False
        if not valid:fail(403,"invalid_password","Current password incorrect")
        hashed=PASSWORDS.hash(valid_password(body["new_password"]))
        with self.db.connect() as c:
            c.execute("UPDATE console_users SET password_hash=%s WHERE user_id=%s",(hashed,user["user_id"]))
            c.execute("UPDATE console_sessions SET revoked=true WHERE user_id=%s AND session_hash<>%s",(user["user_id"],user["session_hash"]))
        return {"changed":True}

    def invite(self,user,role,body):
        if role=='device':exact(body,{'name','allowed_packages'})
        elif isinstance(body,dict) and 'grants' in body:exact(body,{'name','role_prompt','grants'})
        elif isinstance(body,dict):
            exact(body,{'name','device_ids','mode'}|({'role_prompt'} if 'role_prompt' in body else set()))
        else:fail(422,'invalid_request','Invalid invitation')
        if not isinstance(body["name"],str) or not 1<=len(body["name"])<=100:fail(422,"invalid_request","Name required")
        with self.db.connect() as c:
            if role=="device":
                packages=body["allowed_packages"]
                if not isinstance(packages,list) or not 1<=len(packages)<=100 or any(not isinstance(p,str) or not PACKAGE.fullmatch(p) for p in packages):fail(422,"invalid_request","Select valid applications")
                scope={"allowed_packages":sorted(set(packages)|{"com.monica.agent"})}
            elif 'grants' in body:
                scope={'grants':self.validate_grants(c,user,body['grants']),'role_prompt':self.role_prompt(body['role_prompt'])}
            else:
                ids=body["device_ids"]
                if not isinstance(ids,list) or not 1<=len(ids)<=20 or any(not isinstance(x,str) for x in ids) or body["mode"] not in {"read","control"}:fail(422,"invalid_request","Select devices and access mode")
                grants=[]
                for identity in sorted(set(ids)):
                    d=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s",(identity,user["account_id"]))
                    if not d:fail(404,"not_found","Device not found")
                    caps=set(d["capabilities"])
                    if body["mode"]=="read":caps&={"device.read","screen.read","events.read"}
                    packages=[package for package in d["allowed_packages"] if package!="com.monica.agent"]
                    if not packages:fail(422,"invalid_grant","This phone has no Agent-accessible application")
                    grants.append({"device_id":identity,"packages":packages,"capabilities":sorted(caps)})
                scope={"grants":grants,'role_prompt':self.role_prompt(body.get('role_prompt',''))}
            identity=str(uuid.uuid4());token="invite_"+secrets.token_urlsafe(32);expiry=now_ms()+300000
            c.execute("INSERT INTO product_invitations(invitation_id,token_hash,account_id,role,name,scope,expires_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s)",(identity,sha(token),user["account_id"],role,body["name"],Jsonb(scope),expiry))
        value={"version":2,"server_url":self.base_url,"server_key_id":self.keys.key_id,"invitation_token":token,"role":role,"allow_insecure_http":self.base_url.startswith("http://")}
        code="MONICA2."+b64(canonical(value).encode())
        import segno,io
        out=io.BytesIO();segno.make(code,error="m").save(out,kind="svg",scale=3)
        return {"invitation_id":identity,"connection_code":code,"expires_at_ms":expiry,"qr_svg":out.getvalue().decode()}

    @staticmethod
    def role_prompt(value):
        if not isinstance(value,str) or len(value)>12000:fail(422,'invalid_request','Role must contain at most 12000 characters')
        return value

    def validate_grants(self,c,user,values):
        if not isinstance(values,list) or not 1<=len(values)<=20:fail(422,'invalid_grant','Choose 1 to 20 phones')
        result=[];seen=set()
        for value in values:
            exact(value,{'device_id','packages','capabilities'})
            if not isinstance(value['device_id'],str) or value['device_id'] in seen:fail(422,'invalid_grant','Choose distinct phones')
            seen.add(value['device_id'])
            d=one(c,'SELECT * FROM devices WHERE device_id=%s AND account_id=%s',(value['device_id'],user['account_id']))
            if not d:fail(404,'not_found','Phone not found')
            packages=value['packages'];caps=value['capabilities']
            if not isinstance(packages,list) or not packages or any(not isinstance(p,str) for p in packages) or not set(packages)<=set(d['allowed_packages'])-{'com.monica.agent'}:fail(422,'invalid_grant','Select applications from phone policy')
            if not isinstance(caps,list) or any(not isinstance(x,str) for x in caps) or not set(caps)<=CAPABILITIES & set(d['capabilities']) or 'device.read' not in caps:fail(422,'invalid_grant','Select permitted phone capabilities')
            result.append({'device_id':d['device_id'],'packages':sorted(set(packages)),'capabilities':sorted(set(caps))})
        return result

    def agent_policy(self,user,identity,body):
        exact(body,{'name','role_prompt','grants'})
        if not isinstance(body['name'],str) or not 1<=len(body['name'].strip())<=100:fail(422,'invalid_request','Agent name required')
        prompt=self.role_prompt(body['role_prompt'])
        with self.db.connect() as c:
            agent=one(c,"SELECT * FROM product_identities WHERE identity_id=%s AND account_id=%s AND role='agent' AND revoked=false FOR UPDATE",(identity,user['account_id']))
            if not agent:fail(404,'not_found','Agent not found')
            if one(c,'SELECT 1 FROM managed_agents WHERE identity_id=%s',(identity,)):fail(409,'managed_policy_required','Edit this Agent in managed Agent settings')
            grants=self.validate_grants(c,user,body['grants'])
            device_ids=sorted(set(g['device_id'] for g in grants)|{r['device_id'] for r in many(c,'SELECT device_id FROM grants WHERE principal_id=%s',(agent['principal_id'],))})
            for device in device_ids:
                one(c,'SELECT device_id FROM devices WHERE device_id=%s FOR UPDATE',(device,))
                for lease in many(c,'SELECT * FROM leases WHERE principal_id=%s AND device_id=%s AND closed=false FOR UPDATE',(agent['principal_id'],device)):
                    self.db._close_lease(c,lease,'Owner changed Agent role or permission')
            c.execute('UPDATE grants SET revoked=true WHERE principal_id=%s',(agent['principal_id'],))
            for grant in grants:
                c.execute('INSERT INTO grants(principal_id,device_id,packages,capabilities,expires_at_ms) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(principal_id,device_id) DO UPDATE SET packages=excluded.packages,capabilities=excluded.capabilities,expires_at_ms=excluded.expires_at_ms,revoked=false',(agent['principal_id'],grant['device_id'],grant['packages'],grant['capabilities'],FOREVER))
            c.execute('UPDATE product_identities SET name=%s,role_prompt=%s WHERE identity_id=%s',(body['name'].strip(),prompt,identity))
            audit(c,'agent_policy_updated',account=user['account_id'],principal=agent['principal_id'],detail={'identity_id':identity,'grants':grants,'role_changed':prompt!=agent['role_prompt']})
        return next(a for a in self.agents(user)['agents'] if a['identity_id']==identity)

    def profile(self,credential):
        with self.db.connect() as c:
            actor=self.db._auth(c,credential,'agent')
            row=one(c,"SELECT identity_id,name,role_prompt FROM product_identities WHERE principal_id=%s AND revoked=false",(actor['principal_id'],))
            if not row:fail(404,'not_found','Agent profile unavailable')
            row['grants']=many(c,'SELECT device_id,packages,capabilities FROM grants WHERE principal_id=%s AND revoked=false AND expires_at_ms>%s',(actor['principal_id'],now_ms()))
            return row

    def devices(self,user):
        with self.db.connect() as c:
            values=many(c,"SELECT d.*,EXISTS(SELECT 1 FROM product_identities i WHERE i.device_id=d.device_id AND i.role='device') AS has_rsa_identity FROM devices d WHERE d.account_id=%s ORDER BY d.name,d.device_id",(user["account_id"],))
            result=[]
            for d in values:
                lease=one(c,"SELECT * FROM leases WHERE device_id=%s AND closed=false AND expires_at_ms>%s",(d["device_id"],now_ms()))
                result.append({"device_id":d["device_id"],"name":d["name"],"connection_type":"rsa" if d["has_rsa_identity"] else "legacy","online":d["online"] and d["last_seen_ms"]>now_ms()-75000,
                    "last_seen_ms":d["last_seen_ms"],"permissions":d["permissions"],"commands":d["commands"],"allowed_packages":d["allowed_packages"],
                    "control_paused":d["control_paused"] or d["permissions"].get("control_paused") is True,"active_lease":lease_json(lease) if lease else None})
            return {"devices":result}

    def agents(self,user):
        with self.db.connect() as c:
            rows=many(c,"SELECT i.identity_id,i.name,i.role_prompt,i.created_at_ms,i.last_seen_ms,i.revoked,i.principal_id,(m.agent_id IS NOT NULL) AS managed FROM product_identities i LEFT JOIN managed_agents m USING(identity_id) WHERE i.account_id=%s AND i.role='agent' ORDER BY i.created_at_ms DESC",(user["account_id"],))
            for row in rows:
                row["grants"]=many(c,"SELECT device_id,packages AS allowed_packages,capabilities,revoked FROM grants WHERE principal_id=%s",(row.pop("principal_id"),))
            return {"agents":rows}

    def revoke(self,user,identity):
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM product_identities WHERE identity_id=%s AND account_id=%s",(identity,user["account_id"]))
            if not row:fail(404,"not_found","Identity not found")
        self.db.revoke(principal=row["principal_id"],device=row["device_id"])
        with self.db.connect() as c:c.execute("UPDATE product_identities SET revoked=true WHERE identity_id=%s",(identity,))
        return {"revoked":True,"device_id":row["device_id"]}

    def pause(self,user,device,paused):
        if type(paused) is not bool:fail(422,"invalid_request","Paused must be a boolean")
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(device,user["account_id"]))
            if not row:fail(404,"not_found","Device not found")
            c.execute("UPDATE devices SET control_paused=%s WHERE device_id=%s",(paused,device))
            if paused:self.db._close_device_leases(c,device,"Owner paused remote control")
        return {"paused":paused}

    def capture(self,user,device):
        with self.db.connect() as c:
            d=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(device,user["account_id"]))
            if not d:fail(404,"not_found","Device not found")
            if not d["online"] or d["last_seen_ms"]<=now_ms()-75000:fail(503,"device_offline","Phone is offline")
            target=d["permissions"].get("foreground_package")
            if not isinstance(target,str) or not PACKAGE.fullmatch(target):
                fail(409,"wrong_foreground","Open an allowed app on the phone and wait for its foreground report before capturing")
            if target not in d["allowed_packages"]:fail(409,"wrong_foreground","Open an allowed application on the phone before capturing")
            if one(c,'SELECT 1 FROM leases WHERE device_id=%s AND closed=false AND expires_at_ms>%s',(device,now_ms())):fail(409,'lease_conflict','Phone is in use')
            c.execute("INSERT INTO grants(principal_id,device_id,packages,capabilities,expires_at_ms) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(principal_id,device_id) DO UPDATE SET packages=excluded.packages,capabilities=excluded.capabilities,expires_at_ms=excluded.expires_at_ms,revoked=false",(user["principal_id"],device,d["allowed_packages"],["device.read","screen.read","events.read"],FOREVER))
        actor=OwnerCredential(user["principal_id"])
        lease=self.db.acquire(actor,device,{"job_id":"console-capture","target_package":target,"ttl_ms":30000})
        now=now_ms();command={"protocol":"monica.executor.v1","command_id":str(uuid.uuid4()),"device_id":device,"session_id":lease["session_id"],"issued_at_ms":now,"expires_at_ms":now+30000,"name":"capture","parameters":{},"preconditions":{}}
        try:return self.db.submit(actor,device,command)
        except Exception:
            self.db.release(actor,device,lease["lease_id"]);raise

    def command(self,user,identity):
        with self.db.connect() as c:
            row=one(c,"SELECT m.* FROM commands m JOIN devices d USING(device_id) WHERE command_id=%s AND d.account_id=%s",(identity,user["account_id"]))
            if not row:fail(404,"not_found","Command not found")
            result=receipt(row)
            result['request']=row['payload']
            result['timeline']=[{'execution_status':r['payload']['execution_status'],'device_time_ms':r['payload']['device_time_ms'],'receipt_seq':r['receipt_seq']} for r in many(c,'SELECT receipt_seq,payload FROM command_receipts WHERE device_id=%s AND command_id=%s ORDER BY receipt_seq',(row['device_id'],identity))]
            result['created_at_ms']=row['created_at_ms']
        if row["principal_id"]==user["principal_id"] and row["payload"]["name"]=="capture" and row["execution_status"] in {"executed","failed","cancelled","expired","unknown"}:
            self.db.release(OwnerCredential(user["principal_id"]),row["device_id"],row["lease_id"])
        return result

    def logs(self,user,params):
        try:limit=max(1,min(int(params.get("limit","50")),100))
        except Exception:fail(422,"invalid_request","Invalid log limit")
        cursor=params.get("before","");before_time,before_id=FOREVER,"~"
        if cursor:
            from .core import decode_cursor
            try:
                value=json.loads(unb64(cursor,512).decode());before_time=value["at"];before_id=value["id"]
                if type(before_time) is not int or not isinstance(before_id,str):raise ValueError()
            except Exception:fail(422,"invalid_request","Invalid log cursor")
        device=params.get("device_id","");status=params.get("status","")
        with self.db.connect() as c:
            rows=many(c,"SELECT m.*,d.name AS device_name,CASE WHEN u.principal_id IS NOT NULL THEN '工作台' WHEN i.identity_id IS NOT NULL THEN i.name ELSE '历史 Agent' END AS agent_name,l.target_package FROM commands m JOIN devices d USING(device_id) JOIN leases l USING(lease_id) LEFT JOIN product_identities i ON i.principal_id=m.principal_id LEFT JOIN console_users u ON u.principal_id=m.principal_id WHERE d.account_id=%s AND (%s='' OR m.device_id=%s) AND (%s='' OR m.execution_status=%s) AND (m.created_at_ms,m.command_id)<(%s,%s) ORDER BY m.created_at_ms DESC,m.command_id DESC LIMIT %s",(user["account_id"],device,device,status,status,before_time,before_id,limit+1))
            more=len(rows)>limit;rows=rows[:limit];items=[]
            for row in rows:
                items.append({"command_id":row["command_id"],"device_id":row["device_id"],"device_name":row["device_name"],"agent_name":row["agent_name"],"name":row["payload"]["name"],"target_package":row["target_package"],"issued_at_ms":row["created_at_ms"],"delivery_status":row["delivery_status"],"execution_status":row["execution_status"],"error":row["error"],"artifact_id":row["result"].get("frame",{}).get("artifact_id")})
            return {"items":items,"next_cursor":b64(canonical({"at":rows[-1]["created_at_ms"],"id":rows[-1]["command_id"]}).encode()) if more else None}

    def artifact(self,user,identity):
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM artifacts WHERE artifact_id=%s AND account_id=%s AND expires_at_ms>%s",(identity,user["account_id"],now_ms()))
            if not row:fail(404,"not_found","Artifact not found")
            path=Path(row["path"]).resolve()
            if path.parent!=self.db.artifacts or not path.is_file():fail(404,"not_found","Artifact unavailable")
            return path

CREATE TABLE IF NOT EXISTS accounts(account_id text PRIMARY KEY);
CREATE TABLE IF NOT EXISTS principals(principal_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,disabled boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS devices(
 device_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,name text NOT NULL DEFAULT '',
 install_id text,credential_version bigint NOT NULL DEFAULT 1,policy_version bigint NOT NULL DEFAULT 1,
 generation bigint NOT NULL DEFAULT 0,fence bigint NOT NULL DEFAULT 0,online boolean NOT NULL DEFAULT false,
 allowed_packages text[] NOT NULL,capabilities text[] NOT NULL,commands jsonb NOT NULL DEFAULT '[]',
 permissions jsonb NOT NULL DEFAULT '{}',last_seen_ms bigint NOT NULL DEFAULT 0,execution_epoch bigint NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS credentials(
 credential_id text PRIMARY KEY,token_hash text UNIQUE NOT NULL,kind text NOT NULL,account_id text NOT NULL REFERENCES accounts,
 device_id text REFERENCES devices,principal_id text REFERENCES principals,parent_id text REFERENCES credentials,
 expires_at_ms bigint NOT NULL,revoked boolean NOT NULL DEFAULT false,version bigint NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS enrollment_codes(
 code_hash text PRIMARY KEY,device_id text NOT NULL REFERENCES devices,expires_at_ms bigint NOT NULL,consumed boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS grants(
 principal_id text NOT NULL REFERENCES principals,device_id text NOT NULL REFERENCES devices,
 capabilities text[] NOT NULL,packages text[] NOT NULL,expires_at_ms bigint NOT NULL,revoked boolean NOT NULL DEFAULT false,
 PRIMARY KEY(principal_id,device_id));
CREATE TABLE IF NOT EXISTS leases(
 lease_id text PRIMARY KEY,device_id text NOT NULL REFERENCES devices,principal_id text NOT NULL REFERENCES principals,
 job_id text NOT NULL,target_package text NOT NULL,fence bigint NOT NULL,expires_at_ms bigint NOT NULL,
 policy_version bigint NOT NULL,packages text[] NOT NULL,capabilities text[] NOT NULL,closed boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS commands(
 device_id text NOT NULL REFERENCES devices,command_id text NOT NULL,principal_id text NOT NULL REFERENCES principals,
 lease_id text NOT NULL REFERENCES leases,fence bigint NOT NULL,payload jsonb NOT NULL,payload_hash text NOT NULL,
 expires_at_ms bigint NOT NULL,created_at_ms bigint NOT NULL,delivery_status text NOT NULL DEFAULT 'queued',
 execution_status text NOT NULL DEFAULT 'accepted',receipt_seq bigint NOT NULL DEFAULT 0,result jsonb NOT NULL DEFAULT '{}',error jsonb,
 generation bigint,PRIMARY KEY(device_id,command_id));
CREATE INDEX IF NOT EXISTS commands_pending ON commands(device_id,created_at_ms) WHERE delivery_status='queued';
CREATE TABLE IF NOT EXISTS command_receipts(
 device_id text NOT NULL,command_id text NOT NULL,receipt_seq bigint NOT NULL,payload jsonb NOT NULL,
 PRIMARY KEY(device_id,command_id,receipt_seq),FOREIGN KEY(device_id,command_id) REFERENCES commands(device_id,command_id));
CREATE TABLE IF NOT EXISTS device_events(
 cursor_id bigserial PRIMARY KEY,device_id text NOT NULL REFERENCES devices,account_id text NOT NULL,
 install_id text NOT NULL,event_id text NOT NULL,local_seq bigint NOT NULL,raw jsonb NOT NULL,payload_hash text NOT NULL,received_at_ms bigint NOT NULL,
 UNIQUE(device_id,event_id),UNIQUE(device_id,install_id,local_seq));
CREATE TABLE IF NOT EXISTS event_watermarks(device_id text NOT NULL REFERENCES devices,install_id text NOT NULL,acked_seq bigint NOT NULL DEFAULT 0,PRIMARY KEY(device_id,install_id));
CREATE TABLE IF NOT EXISTS artifacts(
 artifact_id text PRIMARY KEY,device_id text NOT NULL REFERENCES devices,account_id text NOT NULL,frame_id text NOT NULL,
 package text NOT NULL,sha256 text NOT NULL,width integer NOT NULL,height integer NOT NULL,bytes bigint NOT NULL,
 created_at_ms bigint NOT NULL,expires_at_ms bigint NOT NULL,path text NOT NULL,UNIQUE(device_id,frame_id));
CREATE TABLE IF NOT EXISTS audit_events(
 audit_id bigserial PRIMARY KEY,at_ms bigint NOT NULL,account_id text,principal_id text,device_id text,action text NOT NULL,detail jsonb NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS server_secrets(name text PRIMARY KEY,value text NOT NULL);
ALTER TABLE devices ADD COLUMN IF NOT EXISTS control_paused boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS product_identities(
 identity_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,role text NOT NULL,
 name text NOT NULL,public_key text NOT NULL,key_fingerprint text NOT NULL,install_id text NOT NULL,
 device_id text REFERENCES devices,principal_id text REFERENCES principals,credential_version bigint,
 created_at_ms bigint NOT NULL,last_seen_ms bigint NOT NULL DEFAULT 0,revoked boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS product_invitations(
 invitation_id text PRIMARY KEY,token_hash text UNIQUE NOT NULL,account_id text NOT NULL REFERENCES accounts,
 role text NOT NULL,name text NOT NULL,scope jsonb NOT NULL,expires_at_ms bigint NOT NULL,
 consumed_identity text REFERENCES product_identities,registration_sha256 text,registration_result jsonb);
CREATE TABLE IF NOT EXISTS product_nonces(identity_id text NOT NULL,jti text NOT NULL,expires_at_ms bigint NOT NULL,PRIMARY KEY(identity_id,jti));
CREATE INDEX IF NOT EXISTS product_nonces_expiry ON product_nonces(expires_at_ms);
CREATE TABLE IF NOT EXISTS console_users(
 user_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,username text UNIQUE NOT NULL,
 display_username text NOT NULL,password_hash text NOT NULL,created_at_ms bigint NOT NULL,
 principal_id text UNIQUE NOT NULL REFERENCES principals);
CREATE TABLE IF NOT EXISTS console_setup(
 token_hash text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,expires_at_ms bigint NOT NULL,
 consumed boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS console_sessions(
 session_hash text PRIMARY KEY,user_id text NOT NULL REFERENCES console_users,csrf_hash text NOT NULL,
 csrf_token text NOT NULL,expires_at_ms bigint NOT NULL,revoked boolean NOT NULL DEFAULT false);
CREATE TABLE IF NOT EXISTS product_settings(name text PRIMARY KEY,value text NOT NULL);
ALTER TABLE product_identities ADD COLUMN IF NOT EXISTS role_prompt text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS remote_inputs(
 input_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,user_id text NOT NULL REFERENCES console_users,
 session_id text NOT NULL,device_id text NOT NULL REFERENCES devices,body_sha256 text NOT NULL,created_at_ms bigint NOT NULL);
CREATE INDEX IF NOT EXISTS remote_inputs_created ON remote_inputs(created_at_ms);

CREATE TABLE IF NOT EXISTS managed_agents(
 agent_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,
 identity_id text UNIQUE NOT NULL REFERENCES product_identities,principal_id text UNIQUE NOT NULL REFERENCES principals,
 name text NOT NULL,role_prompt text NOT NULL,device_id text NOT NULL REFERENCES devices,
 packages text[] NOT NULL,capabilities text[] NOT NULL,allow_reply boolean NOT NULL DEFAULT false,
 trigger jsonb NOT NULL,model jsonb NOT NULL,model_secret text,
 enabled boolean NOT NULL DEFAULT false,enabled_at_ms bigint NOT NULL DEFAULT 0,cursor_id bigint NOT NULL DEFAULT 0,
 created_at_ms bigint NOT NULL,updated_at_ms bigint NOT NULL);
CREATE TABLE IF NOT EXISTS managed_agent_runs(
 run_id text PRIMARY KEY,agent_id text NOT NULL REFERENCES managed_agents,account_id text NOT NULL REFERENCES accounts,
 device_id text NOT NULL REFERENCES devices,event_id text NOT NULL,event_cursor bigint NOT NULL,message_hash text NOT NULL,
 state text NOT NULL,reason_code text,started_at_ms bigint NOT NULL,finished_at_ms bigint,
 stages jsonb NOT NULL DEFAULT '[]',usage jsonb NOT NULL DEFAULT '{}',elapsed_ms bigint,feedback jsonb,
 config_version bigint,config_snapshot jsonb,
 UNIQUE(agent_id,message_hash));
CREATE INDEX IF NOT EXISTS managed_agent_runs_owner ON managed_agent_runs(account_id,started_at_ms DESC);
ALTER TABLE managed_agent_runs ADD COLUMN IF NOT EXISTS feedback jsonb;
ALTER TABLE managed_agent_runs ADD COLUMN IF NOT EXISTS config_version bigint;
ALTER TABLE managed_agent_runs ADD COLUMN IF NOT EXISTS config_snapshot jsonb;
CREATE TABLE IF NOT EXISTS managed_agent_sent(
 agent_id text NOT NULL REFERENCES managed_agents,conversation_hash text NOT NULL,text_hash text NOT NULL,
 sent_at_ms bigint NOT NULL,run_id text NOT NULL REFERENCES managed_agent_runs,
 PRIMARY KEY(agent_id,conversation_hash,text_hash));
CREATE TABLE IF NOT EXISTS managed_agent_contexts(
 context_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,
 agent_id text NOT NULL REFERENCES managed_agents,device_id text NOT NULL REFERENCES devices,
 package text NOT NULL,conversation_hash text NOT NULL,config_version bigint NOT NULL,
 turns jsonb NOT NULL DEFAULT '[]',updated_at_ms bigint NOT NULL,expires_at_ms bigint NOT NULL,
 UNIQUE(account_id,agent_id,device_id,package,conversation_hash,config_version));
CREATE INDEX IF NOT EXISTS managed_agent_context_expiry ON managed_agent_contexts(expires_at_ms);
CREATE INDEX IF NOT EXISTS managed_agent_context_recent ON managed_agent_contexts(agent_id,updated_at_ms DESC);

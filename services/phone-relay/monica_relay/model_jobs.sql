CREATE TABLE IF NOT EXISTS relay_model_jobs(
 job_id text PRIMARY KEY,account_id text NOT NULL REFERENCES accounts,
 agent_id text NOT NULL REFERENCES managed_agents,run_id text NOT NULL REFERENCES managed_agent_runs,
 config_version bigint NOT NULL,bot_identity_id text NOT NULL REFERENCES product_identities,
 device_id text NOT NULL REFERENCES devices,packages text[] NOT NULL,requires_screen boolean NOT NULL,
 model text NOT NULL,messages jsonb,status text NOT NULL DEFAULT 'queued',
 created_at_ms bigint NOT NULL,expires_at_ms bigint NOT NULL,claimed_at_ms bigint,
 claim_hash text,result_hash text,action jsonb,usage jsonb,error_code text);
CREATE INDEX IF NOT EXISTS relay_model_jobs_pending ON relay_model_jobs(bot_identity_id,created_at_ms) WHERE status='queued';
CREATE TABLE IF NOT EXISTS relay_bot_heartbeats(
 identity_id text PRIMARY KEY REFERENCES product_identities,last_seen_at_ms bigint NOT NULL);

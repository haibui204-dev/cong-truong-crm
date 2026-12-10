ALTER TABLE projects ADD COLUMN name text NOT NULL DEFAULT 'Dự án'
    CHECK (char_length(name) BETWEEN 1 AND 120);

CREATE TABLE sandbox_credentials (
    account_id uuid PRIMARY KEY REFERENCES accounts,
    login text NOT NULL UNIQUE CHECK (login ~ '^[a-z0-9_-]{1,40}$'),
    display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 120),
    salt bytea NOT NULL CHECK (octet_length(salt)=16),
    verifier bytea NOT NULL CHECK (octet_length(verifier)=32),
    enabled boolean NOT NULL DEFAULT true
);

CREATE TABLE sandbox_sessions (
    account_id uuid PRIMARY KEY REFERENCES sandbox_credentials,
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash)=32),
    expires_at timestamptz NOT NULL
);

CREATE INDEX project_members_account ON project_members (account_id,workspace_id,project_id);

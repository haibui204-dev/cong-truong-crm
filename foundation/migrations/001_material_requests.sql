CREATE TABLE workspaces (
    id uuid PRIMARY KEY
);

CREATE TABLE accounts (
    id uuid PRIMARY KEY
);

CREATE TABLE projects (
    workspace_id uuid NOT NULL REFERENCES workspaces,
    id uuid NOT NULL,
    PRIMARY KEY (workspace_id, id)
);

CREATE TABLE project_members (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES accounts,
    role text NOT NULL CHECK (role IN ('member', 'manager')),
    PRIMARY KEY (workspace_id, project_id, account_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

CREATE TABLE material_requests (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    author_id uuid NOT NULL REFERENCES accounts,
    state text NOT NULL CHECK (state IN ('submitted', 'returned', 'approved')),
    version integer NOT NULL CHECK (version >= revision),
    revision integer NOT NULL CHECK (revision > 0),
    policy_version smallint NOT NULL DEFAULT 1 CHECK (policy_version = 1),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);
CREATE INDEX material_requests_author
    ON material_requests (workspace_id, project_id, author_id, id);

CREATE TABLE material_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    request_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    justification text NOT NULL CHECK (char_length(justification) BETWEEN 1 AND 1000),
    estimate_vnd bigint NOT NULL CHECK (estimate_vnd BETWEEN 1 AND 9007199254740991),
    submitted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, request_id, revision),
    FOREIGN KEY (workspace_id, project_id, request_id) REFERENCES material_requests
);

ALTER TABLE material_requests ADD CONSTRAINT material_current_revision
    FOREIGN KEY (workspace_id, project_id, id, revision)
    REFERENCES material_revisions DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE material_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    request_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    revision integer NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    previous_state text,
    state text NOT NULL,
    policy_version smallint NOT NULL CHECK (policy_version = 1),
    reason text,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, request_id, version),
    FOREIGN KEY (workspace_id, project_id, request_id, revision) REFERENCES material_revisions,
    CHECK ((state = 'submitted' AND reason IS NULL AND
               ((previous_state IS NULL AND version = 1 AND revision = 1) OR
                (previous_state IS NOT NULL AND previous_state = 'returned' AND version > 1)))
           OR (state IN ('approved', 'returned') AND previous_state IS NOT NULL
               AND previous_state = 'submitted' AND reason IS NOT NULL
               AND char_length(reason) BETWEEN 1 AND 1000))
);

CREATE TABLE material_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    request_id uuid NOT NULL,
    version integer NOT NULL,
    PRIMARY KEY (workspace_id, project_id, actor_id, key),
    FOREIGN KEY (workspace_id, project_id, request_id, version)
        REFERENCES material_events DEFERRABLE INITIALLY DEFERRED
);

CREATE FUNCTION material_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'material history is append-only' USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER material_revisions_immutable BEFORE UPDATE OR DELETE ON material_revisions
    FOR EACH ROW EXECUTE FUNCTION material_prevent_rewrite();
CREATE TRIGGER material_events_immutable BEFORE UPDATE OR DELETE ON material_events
    FOR EACH ROW EXECUTE FUNCTION material_prevent_rewrite();

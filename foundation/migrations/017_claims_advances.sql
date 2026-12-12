-- Rows 19-20: payment claims and advances/settlement.
-- Claims reference certificates only (ADR-28 §4): a claim never reads or links
-- installed work. Certified money is the certificate quantity times the exact
-- agreement line version rate; every link is immutable and a claim revision can
-- never exceed the certificates it cites. Revisions are append-only and each
-- decision (submit/return/approve) is an immutable actor/time snapshot. Advances
-- are recorded in integer VND and an application to a settlement is unique per
-- advance, so the same advance can never be applied twice; an exact replay of a
-- command returns its original receipt. Recognition and allocation (payables and
-- payments) are deliberately absent and belong to S5-003.

CREATE TABLE payment_claims (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    party_type text NOT NULL CHECK (party_type IN ('owner', 'subcontract')),
    party_id uuid NOT NULL,
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, party_id)
        REFERENCES project_counterparties (workspace_id, project_id, id)
);

CREATE TABLE claim_revisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    supersedes_revision integer,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    note text CHECK (note IS NULL OR char_length(note) BETWEEN 1 AND 1000),
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    actor_id uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, claim_id, revision),
    FOREIGN KEY (workspace_id, project_id, claim_id)
        REFERENCES payment_claims (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, claim_id, supersedes_revision)
        REFERENCES claim_revisions (workspace_id, project_id, claim_id, revision),
    CHECK ((revision = 1 AND supersedes_revision IS NULL AND reason IS NULL)
           OR (revision > 1 AND supersedes_revision = revision - 1 AND reason IS NOT NULL))
);

CREATE TABLE claim_certificate_links (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    revision integer NOT NULL,
    certificate_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    PRIMARY KEY (workspace_id, project_id, claim_id, revision, certificate_id),
    FOREIGN KEY (workspace_id, project_id, claim_id, revision)
        REFERENCES claim_revisions (workspace_id, project_id, claim_id, revision),
    FOREIGN KEY (workspace_id, project_id, certificate_id)
        REFERENCES certification_certificates (workspace_id, project_id, id)
);
CREATE INDEX claim_certificate_links_certificate
    ON claim_certificate_links (workspace_id, project_id, certificate_id);

CREATE TABLE claim_decisions (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    claim_id uuid NOT NULL,
    revision integer NOT NULL,
    seq integer NOT NULL CHECK (seq > 0),
    action text NOT NULL CHECK (action IN ('submit', 'return', 'approve')),
    actor_id uuid NOT NULL REFERENCES accounts,
    decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    reason text CHECK (reason IS NULL OR char_length(reason) BETWEEN 1 AND 1000),
    command_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    PRIMARY KEY (workspace_id, project_id, claim_id, revision, seq),
    UNIQUE (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id, claim_id, revision)
        REFERENCES claim_revisions (workspace_id, project_id, claim_id, revision),
    CHECK ((action = 'submit' AND reason IS NULL)
           OR (action = 'return' AND reason IS NOT NULL)
           OR action = 'approve')
);

CREATE TABLE advances (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    counterparty_id uuid NOT NULL,
    agreement_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    received_on date NOT NULL,
    note text CHECK (note IS NULL OR char_length(note) BETWEEN 1 AND 1000),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, counterparty_id)
        REFERENCES project_counterparties (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, agreement_id)
        REFERENCES agreements (workspace_id, project_id, id)
);

CREATE TABLE settlements (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    counterparty_id uuid NOT NULL,
    agreement_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    settled_on date NOT NULL,
    note text CHECK (note IS NULL OR char_length(note) BETWEEN 1 AND 1000),
    created_by uuid NOT NULL REFERENCES accounts,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects,
    FOREIGN KEY (workspace_id, project_id, counterparty_id)
        REFERENCES project_counterparties (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, agreement_id)
        REFERENCES agreements (workspace_id, project_id, id)
);

CREATE TABLE settlement_advance_applications (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    settlement_id uuid NOT NULL,
    advance_id uuid NOT NULL,
    amount_vnd bigint NOT NULL CHECK (amount_vnd BETWEEN 1 AND 999999999999),
    actor_id uuid NOT NULL REFERENCES accounts,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, settlement_id, advance_id),
    -- One recovery application per advance: applying the same advance twice is
    -- impossible even through a different settlement or connection.
    UNIQUE (workspace_id, project_id, advance_id),
    FOREIGN KEY (workspace_id, project_id, settlement_id)
        REFERENCES settlements (workspace_id, project_id, id),
    FOREIGN KEY (workspace_id, project_id, advance_id)
        REFERENCES advances (workspace_id, project_id, id)
);

CREATE TABLE commercial_commands (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('create', 'submit', 'return', 'amend', 'approve',
                                           'advance', 'settlement')),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    result jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, project_id, actor_id, command_key),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects
);

-- Append-only history: claim identities, revisions, links, decisions, advances,
-- settlements, applications and receipts are never rewritten or deleted.
CREATE FUNCTION commercial_prevent_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    RAISE EXCEPTION 'Commercial history is append-only' USING ERRCODE = '23514';
END;
$$;
REVOKE ALL ON FUNCTION commercial_prevent_rewrite() FROM PUBLIC;
CREATE TRIGGER payment_claims_immutable BEFORE UPDATE OR DELETE ON payment_claims
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER claim_revisions_immutable BEFORE UPDATE OR DELETE ON claim_revisions
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER claim_certificate_links_immutable BEFORE UPDATE OR DELETE
    ON claim_certificate_links FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER claim_decisions_immutable BEFORE UPDATE OR DELETE ON claim_decisions
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER advances_immutable BEFORE UPDATE OR DELETE ON advances
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER settlements_immutable BEFORE UPDATE OR DELETE ON settlements
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER settlement_advance_applications_immutable BEFORE UPDATE OR DELETE
    ON settlement_advance_applications FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();
CREATE TRIGGER commercial_commands_immutable BEFORE UPDATE OR DELETE ON commercial_commands
    FOR EACH ROW EXECUTE FUNCTION commercial_prevent_rewrite();

-- An amendment is only possible from the immediately preceding returned
-- revision; the previous revision itself stays readable and untouched.
CREATE FUNCTION claim_revision_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous_action text;
BEGIN
    IF NEW.revision = 1 THEN
        IF NEW.supersedes_revision IS NOT NULL OR NEW.reason IS NOT NULL THEN
            RAISE EXCEPTION 'First claim revision has no predecessor or reason'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.supersedes_revision IS DISTINCT FROM NEW.revision - 1 OR NEW.reason IS NULL THEN
        RAISE EXCEPTION 'Claim amendments must supersede the exact previous revision with a reason'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT d.action FROM %1$I.claim_decisions d
        WHERE d.workspace_id = $1 AND d.project_id = $2 AND d.claim_id = $3
          AND d.revision = $4
        ORDER BY d.seq DESC LIMIT 1
    $query$, TG_TABLE_SCHEMA) INTO previous_action
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.supersedes_revision;
    IF previous_action IS DISTINCT FROM 'return' THEN
        RAISE EXCEPTION 'Claim amendment requires the prior revision to be returned'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION claim_revision_check() FROM PUBLIC;
CREATE TRIGGER claim_revisions_check BEFORE INSERT ON claim_revisions
    FOR EACH ROW EXECUTE FUNCTION claim_revision_check();

-- Links cite certificates of the claim's own party and never exceed a single
-- certificate's certified amount. The total per revision is checked at commit.
CREATE FUNCTION claim_link_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    certificate record;
    claim_party record;
    certified numeric;
    has_decision boolean;
BEGIN
    EXECUTE format($query$
        SELECT c.party_type, c.party_id, c.quantity::text AS quantity, lv.rate_vnd::text AS rate
        FROM %1$I.certification_certificates c
        JOIN %1$I.agreement_line_versions lv
          ON (lv.workspace_id, lv.project_id, lv.agreement_id, lv.line_id, lv.version)
           = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
        WHERE c.workspace_id = $1 AND c.project_id = $2 AND c.id = $3
    $query$, TG_TABLE_SCHEMA) INTO certificate
        USING NEW.workspace_id, NEW.project_id, NEW.certificate_id;
    IF certificate IS NULL THEN
        RAISE EXCEPTION 'Claim certificate is missing' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT party_type, party_id FROM %1$I.payment_claims
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO claim_party
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id;
    IF (certificate.party_type, certificate.party_id)
       IS DISTINCT FROM (claim_party.party_type, claim_party.party_id) THEN
        RAISE EXCEPTION 'Claim certificate belongs to another party' USING ERRCODE = '23514';
    END IF;
    certified := round(certificate.quantity::numeric * certificate.rate::numeric);
    IF certified <> trunc(certified) THEN
        RAISE EXCEPTION 'Certificate certified amount is not integral VND' USING ERRCODE = '23514';
    END IF;
    IF NEW.amount_vnd > certified THEN
        RAISE EXCEPTION 'Claim link exceeds the certificate certified amount'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.claim_decisions d
            WHERE d.workspace_id = $1 AND d.project_id = $2
              AND d.claim_id = $3 AND d.revision = $4)
    $query$, TG_TABLE_SCHEMA) INTO has_decision
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.revision;
    IF has_decision THEN
        RAISE EXCEPTION 'Claim links are immutable once a revision is submitted'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION claim_link_check() FROM PUBLIC;
CREATE TRIGGER claim_certificate_links_check BEFORE INSERT ON claim_certificate_links
    FOR EACH ROW EXECUTE FUNCTION claim_link_check();

-- The cited total must match its revision at commit even when links are written
-- directly; a later link insert cannot silently inflate a draft claim.
CREATE FUNCTION claim_link_balance() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    total bigint;
    expected bigint;
BEGIN
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint,
               (SELECT amount_vnd FROM %1$I.claim_revisions r
                WHERE r.workspace_id = $1 AND r.project_id = $2
                  AND r.claim_id = $3 AND r.revision = $4)
        FROM %1$I.claim_certificate_links l
        WHERE l.workspace_id = $1 AND l.project_id = $2 AND l.claim_id = $3 AND l.revision = $4
    $query$, TG_TABLE_SCHEMA) INTO total, expected
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.revision;
    IF total IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Claim revision links must sum to the claim amount'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION claim_link_balance() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER claim_certificate_links_balance
    AFTER INSERT ON claim_certificate_links DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION claim_link_balance();

-- Deferred balance: a revision's cited amounts must add up exactly to the claim
-- amount at transaction commit, no matter the insert order.
CREATE FUNCTION claim_revision_balance() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    total bigint;
    link_count integer;
BEGIN
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint AS total, count(*)::integer AS links
        FROM %1$I.claim_certificate_links
        WHERE workspace_id = $1 AND project_id = $2 AND claim_id = $3 AND revision = $4
    $query$, TG_TABLE_SCHEMA) INTO total, link_count
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.revision;
    IF link_count = 0 THEN
        RAISE EXCEPTION 'Claim revision must cite at least one certificate'
            USING ERRCODE = '23514';
    END IF;
    IF total <> NEW.amount_vnd THEN
        RAISE EXCEPTION 'Claim revision links must sum to the claim amount'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION claim_revision_balance() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER claim_revisions_balance
    AFTER INSERT ON claim_revisions DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION claim_revision_balance();

-- Decisions are a strict state machine and only a project manager may record
-- one. Submission (and approval) re-check every cited certificate against all
-- other submitted/approved claims; a returned revision releases its capacity.
CREATE FUNCTION claim_decision_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    previous_action text;
    manager boolean;
    link record;
    certified numeric;
    claimed bigint;
    claim_party record;
BEGIN
    EXECUTE format($query$
        SELECT EXISTS (SELECT 1 FROM %1$I.project_members m
            WHERE m.workspace_id = $1 AND m.project_id = $2
              AND m.account_id = $3 AND m.role = 'manager')
    $query$, TG_TABLE_SCHEMA) INTO manager
        USING NEW.workspace_id, NEW.project_id, NEW.actor_id;
    IF NOT manager THEN
        RAISE EXCEPTION 'Claim decisions require a project manager' USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT d.action FROM %1$I.claim_decisions d
        WHERE d.workspace_id = $1 AND d.project_id = $2
          AND d.claim_id = $3 AND d.revision = $4 AND d.seq = $5
    $query$, TG_TABLE_SCHEMA) INTO previous_action
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.revision, NEW.seq - 1;
    IF NEW.seq = 1 THEN
        IF NEW.action <> 'submit' THEN
            RAISE EXCEPTION 'A claim revision starts with submit' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF previous_action IS DISTINCT FROM 'submit'
           OR NEW.action NOT IN ('return', 'approve') THEN
            RAISE EXCEPTION 'Invalid claim decision transition' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.action <> 'submit' THEN
        RETURN NEW;
    END IF;
    EXECUTE format($query$
        SELECT party_type, party_id FROM %1$I.payment_claims
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO claim_party
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id;
    FOR link IN
        EXECUTE format($query$
            SELECT l.certificate_id, l.amount_vnd,
                   c.party_type, c.party_id, c.quantity::text AS quantity, lv.rate_vnd::text AS rate
            FROM %1$I.claim_certificate_links l
            JOIN %1$I.certification_certificates c
              ON (c.workspace_id, c.project_id, c.id) = (l.workspace_id, l.project_id, l.certificate_id)
            JOIN %1$I.agreement_line_versions lv
              ON (lv.workspace_id, lv.project_id, lv.agreement_id, lv.line_id, lv.version)
               = (c.workspace_id, c.project_id, c.agreement_id, c.line_id, c.contract_version)
            WHERE l.workspace_id = $1 AND l.project_id = $2 AND l.claim_id = $3 AND l.revision = $4
        $query$, TG_TABLE_SCHEMA)
        USING NEW.workspace_id, NEW.project_id, NEW.claim_id, NEW.revision
    LOOP
        IF (link.party_type, link.party_id)
           IS DISTINCT FROM (claim_party.party_type, claim_party.party_id) THEN
            RAISE EXCEPTION 'Claim certificate belongs to another party' USING ERRCODE = '23514';
        END IF;
        certified := round(link.quantity::numeric * link.rate::numeric);
        IF certified <> trunc(certified) THEN
            RAISE EXCEPTION 'Certificate certified amount is not integral VND' USING ERRCODE = '23514';
        END IF;
        EXECUTE format($query$
            WITH latest AS (
                SELECT DISTINCT ON (d.claim_id, d.revision) d.claim_id, d.revision, d.action
                FROM %1$I.claim_decisions d
                WHERE d.workspace_id = $1 AND d.project_id = $2
                ORDER BY d.claim_id, d.revision, d.seq DESC)
            SELECT COALESCE(sum(l.amount_vnd), 0)::bigint
            FROM %1$I.claim_certificate_links l
            JOIN latest d USING (claim_id, revision)
            WHERE l.workspace_id = $1 AND l.project_id = $2 AND l.certificate_id = $3
              AND d.action IN ('submit', 'approve')
        $query$, TG_TABLE_SCHEMA) INTO claimed
            USING NEW.workspace_id, NEW.project_id, link.certificate_id;
        IF claimed > certified THEN
            RAISE EXCEPTION 'Claim exceeds the certificate certified amount' USING ERRCODE = '23514';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION claim_decision_check() FROM PUBLIC;
CREATE TRIGGER claim_decisions_check BEFORE INSERT ON claim_decisions
    FOR EACH ROW EXECUTE FUNCTION claim_decision_check();

-- An advance or settlement is always tied to the agreement of the recorded
-- counterparty; an application stays within both the advance and the settlement.
CREATE FUNCTION commercial_agreement_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    agreement_counterparty uuid;
BEGIN
    EXECUTE format($query$
        SELECT counterparty_id FROM %1$I.agreements
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO agreement_counterparty
        USING NEW.workspace_id, NEW.project_id, NEW.agreement_id;
    IF agreement_counterparty IS DISTINCT FROM NEW.counterparty_id THEN
        RAISE EXCEPTION 'Commercial record agreement belongs to another counterparty'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION commercial_agreement_check() FROM PUBLIC;
CREATE TRIGGER advances_agreement_check BEFORE INSERT ON advances
    FOR EACH ROW EXECUTE FUNCTION commercial_agreement_check();
CREATE TRIGGER settlements_agreement_check BEFORE INSERT ON settlements
    FOR EACH ROW EXECUTE FUNCTION commercial_agreement_check();

CREATE FUNCTION settlement_application_check() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    advance record;
    settlement record;
    used bigint;
BEGIN
    EXECUTE format($query$
        SELECT counterparty_id, agreement_id, amount_vnd::bigint AS amount_vnd
        FROM %1$I.advances
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO advance
        USING NEW.workspace_id, NEW.project_id, NEW.advance_id;
    EXECUTE format($query$
        SELECT counterparty_id, agreement_id, amount_vnd::bigint AS amount_vnd
        FROM %1$I.settlements
        WHERE workspace_id = $1 AND project_id = $2 AND id = $3
    $query$, TG_TABLE_SCHEMA) INTO settlement
        USING NEW.workspace_id, NEW.project_id, NEW.settlement_id;
    IF advance IS NULL OR settlement IS NULL THEN
        RAISE EXCEPTION 'Settlement application source is missing' USING ERRCODE = '23514';
    END IF;
    IF (advance.counterparty_id, advance.agreement_id)
       IS DISTINCT FROM (settlement.counterparty_id, settlement.agreement_id) THEN
        RAISE EXCEPTION 'Advance and settlement belong to different contracts'
            USING ERRCODE = '23514';
    END IF;
    IF NEW.amount_vnd > advance.amount_vnd OR NEW.amount_vnd > settlement.amount_vnd THEN
        RAISE EXCEPTION 'Settlement application exceeds its advance or settlement'
            USING ERRCODE = '23514';
    END IF;
    EXECUTE format($query$
        SELECT COALESCE(sum(amount_vnd), 0)::bigint FROM %1$I.settlement_advance_applications
        WHERE workspace_id = $1 AND project_id = $2 AND settlement_id = $3
    $query$, TG_TABLE_SCHEMA) INTO used
        USING NEW.workspace_id, NEW.project_id, NEW.settlement_id;
    IF used + NEW.amount_vnd > settlement.amount_vnd THEN
        RAISE EXCEPTION 'Settlement applications exceed the settlement amount'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION settlement_application_check() FROM PUBLIC;
CREATE TRIGGER settlement_advance_applications_check BEFORE INSERT
    ON settlement_advance_applications
    FOR EACH ROW EXECUTE FUNCTION settlement_application_check();

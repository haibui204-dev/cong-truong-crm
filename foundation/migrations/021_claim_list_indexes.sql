-- Bound chronological scans by project, including the party-filtered endpoint.
-- UUID disambiguates equal creation timestamps without an OFFSET scan.
CREATE INDEX payment_claims_project_created
    ON payment_claims (workspace_id, project_id, created_at, id);

CREATE INDEX payment_claims_party_created
    ON payment_claims (workspace_id, project_id, party_type, party_id, created_at, id);

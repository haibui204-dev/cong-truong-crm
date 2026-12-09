-- Project files (007; applies after 006_technical_dossiers.sql which creates
-- technical_revisions; filename sort order is the apply order in migrate.py).
-- Upgrade path: schemas at 006 dossiers apply only 007; clean installs apply 001-007.
ALTER TABLE technical_revisions
    ADD COLUMN file_id uuid,
    ADD COLUMN file_name text,
    ADD COLUMN file_media_type text,
    ADD COLUMN file_size integer,
    ADD COLUMN file_sha256 bytea,
    ADD CONSTRAINT technical_revision_file_complete CHECK (
        (file_id IS NULL AND file_name IS NULL AND file_media_type IS NULL AND
         file_size IS NULL AND file_sha256 IS NULL)
        OR (file_id IS NOT NULL AND file_name IS NOT NULL AND file_media_type IS NOT NULL AND
            file_size IS NOT NULL AND file_sha256 IS NOT NULL AND
            char_length(file_name) BETWEEN 5 AND 96 AND file_size BETWEEN 1 AND 16384 AND
            octet_length(file_sha256) = 32 AND
            ((file_media_type = 'text/plain' AND lower(right(file_name, 4)) = '.txt') OR
             (file_media_type = 'image/png' AND lower(right(file_name, 4)) = '.png')))
    );

CREATE UNIQUE INDEX technical_revision_file_id ON technical_revisions (file_id) WHERE file_id IS NOT NULL;

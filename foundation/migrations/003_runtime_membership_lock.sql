-- Only the migration owner may create this helper. Runtime has no membership writes.
DO $migration$
DECLARE
    target_schema pg_catalog.text := pg_catalog.current_schema();
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles
               WHERE rolname = CURRENT_USER AND (rolsuper OR rolbypassrls)) THEN
        RAISE EXCEPTION 'Use a non-superuser migration owner for the membership helper';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace
                   WHERE nspname = target_schema
                     AND nspowner = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = CURRENT_USER)) THEN
        RAISE EXCEPTION 'The migration role must own the target schema';
    END IF;

    EXECUTE pg_catalog.format($create$
        CREATE FUNCTION %I.material_lock_membership(
            p_workspace pg_catalog.uuid, p_project pg_catalog.uuid, p_actor pg_catalog.uuid
        ) RETURNS pg_catalog.text
        LANGUAGE plpgsql VOLATILE STRICT SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $function$
        DECLARE
            member_role pg_catalog.text;
        BEGIN
            SELECT member.role INTO member_role FROM %I.project_members AS member
            WHERE member.workspace_id = p_workspace
              AND member.project_id = p_project
              AND member.account_id = p_actor
            FOR SHARE;
            RETURN member_role;
        END;
        $function$
    $create$, target_schema, target_schema);
    EXECUTE pg_catalog.format(
        'REVOKE ALL ON FUNCTION %I.material_lock_membership(pg_catalog.uuid,pg_catalog.uuid,pg_catalog.uuid) FROM PUBLIC',
        target_schema);
END;
$migration$;

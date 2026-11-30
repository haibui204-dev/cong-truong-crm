CREATE TABLE project_tasks (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    assignee uuid NOT NULL REFERENCES accounts,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 150),
    scope text NOT NULL CHECK (char_length(scope) BETWEEN 1 AND 2000),
    acceptance text NOT NULL CHECK (char_length(acceptance) BETWEEN 1 AND 1500),
    due date NOT NULL,
    status text NOT NULL DEFAULT 'todo' CHECK (status IN ('todo','doing','blocked','done')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (workspace_id,project_id,id),
    FOREIGN KEY (workspace_id,project_id) REFERENCES projects
);
CREATE INDEX project_tasks_assigned ON project_tasks (workspace_id,project_id,assignee,id);
CREATE TABLE task_events (
    workspace_id uuid NOT NULL,
    project_id uuid NOT NULL,
    task_id uuid NOT NULL,
    version integer NOT NULL,
    actor uuid NOT NULL REFERENCES accounts,
    command_key uuid NOT NULL,
    fingerprint text NOT NULL,
    previous_status text,
    status text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id,project_id,task_id,version),
    UNIQUE (workspace_id,project_id,actor,command_key),
    FOREIGN KEY (workspace_id,project_id,task_id) REFERENCES project_tasks
);

CREATE TRIGGER task_events_immutable BEFORE UPDATE OR DELETE ON task_events
    FOR EACH ROW EXECUTE FUNCTION material_prevent_rewrite();
ALTER TABLE task_events ADD CHECK (
    status IN ('todo','doing','blocked','done') AND
    ((version=1 AND previous_status IS NULL AND status='todo') OR
     (version>1 AND previous_status IS NOT NULL AND previous_status IN ('todo','doing','blocked','done')
      AND previous_status<>status))
);

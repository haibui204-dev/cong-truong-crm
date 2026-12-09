-- No-op task updates now record an idempotency receipt, so a self-transition
-- is permitted as a command-key reservation. The application still changes
-- status only on real updates; a no-op only advances the version.
ALTER TABLE task_events DROP CONSTRAINT task_events_check;
ALTER TABLE task_events ADD CHECK (
    status IN ('todo','doing','blocked','done') AND
    ((version=1 AND previous_status IS NULL AND status='todo') OR
     (version>1 AND previous_status IS NOT NULL AND previous_status IN ('todo','doing','blocked','done')))
);

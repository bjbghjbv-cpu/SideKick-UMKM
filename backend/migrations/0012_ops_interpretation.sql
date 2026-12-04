-- T6a-4: an interpretation chain may belong to one stored plan, like it may belong to one What-If scenario.
ALTER TABLE recommendation_runs ADD COLUMN plan_id uuid;
ALTER TABLE recommendation_runs ADD FOREIGN KEY (plan_id, business_id) REFERENCES ops_plans(id, business_id);
ALTER TABLE recommendation_runs ADD CONSTRAINT rec_runs_one_subject CHECK (scenario_id IS NULL OR plan_id IS NULL);
DROP INDEX rec_runs_one_active;
CREATE UNIQUE INDEX rec_runs_one_active ON recommendation_runs
    (version_id, coalesce(scenario_id, '00000000-0000-0000-0000-000000000000'::uuid),
     coalesce(plan_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE status IN ('berjalan', 'menunggu_pemilik');

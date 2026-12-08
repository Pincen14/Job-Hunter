-- Lowongan yang pernah dirujuk sebagai duplikat & run lama tetap bisa dihapus.
ALTER TABLE jobs DROP CONSTRAINT jobs_duplicate_of_fkey,
    ADD CONSTRAINT jobs_duplicate_of_fkey FOREIGN KEY (duplicate_of) REFERENCES jobs (id) ON DELETE SET NULL;

ALTER TABLE job_scores DROP CONSTRAINT job_scores_run_id_fkey,
    ADD CONSTRAINT job_scores_run_id_fkey FOREIGN KEY (run_id) REFERENCES runs (id) ON DELETE SET NULL;

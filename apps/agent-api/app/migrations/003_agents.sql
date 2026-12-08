-- Hasil application_kit (gap, saran CV, cover letter, hasil claim check) per lamaran.
ALTER TABLE applications ADD COLUMN kit jsonb;

-- Chat: banyak run berbagi satu thread percakapan (thread_id = ID chat Telegram).
ALTER TABLE runs ADD COLUMN thread_id text;

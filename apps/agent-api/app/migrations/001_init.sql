CREATE EXTENSION IF NOT EXISTS vector;

-- Status tiap run Agent API (docs/ARCHITECTURE.md §13). id = thread_id checkpointer.
CREATE TABLE runs (
    id           uuid PRIMARY KEY,
    graph        text NOT NULL,
    status       text NOT NULL CHECK (status IN ('running', 'interrupted', 'completed', 'failed')),
    input        jsonb NOT NULL DEFAULT '{}',
    output       jsonb,
    interrupt    jsonb,
    error        text,
    callback_url text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE jobs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source       text NOT NULL,
    url          text,
    url_hash     text UNIQUE,
    raw_text     text NOT NULL,
    normalized   jsonb,
    embedding    vector,  -- tanpa dimensi tetap: model embedding diatur lewat env
    status       text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'screened', 'needs_review')),
    duplicate_of uuid REFERENCES jobs (id),
    posted_at    timestamptz,
    deadline     date,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX jobs_created_at_idx ON jobs (created_at);

CREATE TABLE job_scores (
    id               bigserial PRIMARY KEY,
    job_id           uuid NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    run_id           uuid REFERENCES runs (id),
    fit_score        smallint CHECK (fit_score BETWEEN 0 AND 100),
    breakdown        jsonb,
    reasons          jsonb,
    missing_info     jsonb,
    confidence       real,
    red_flag_risk    text CHECK (red_flag_risk IN ('low', 'medium', 'high')),
    red_flag_signals jsonb,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX job_scores_job_id_idx ON job_scores (job_id);

-- Satu pengguna: profil selalu baris id = 1.
CREATE TABLE profile (
    id           smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    skills       jsonb NOT NULL DEFAULT '[]',
    experiences  jsonb NOT NULL DEFAULT '[]',  -- fakta terverifikasi, satu-satunya sumber untuk CV & cover letter
    interests    jsonb NOT NULL DEFAULT '[]',
    location     jsonb NOT NULL DEFAULT '{}',
    expectations jsonb NOT NULL DEFAULT '{}',
    dealbreakers jsonb NOT NULL DEFAULT '[]',
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- Bobot baru hanya berlaku setelah approved_at terisi.
CREATE TABLE preference_weights (
    version     serial PRIMARY KEY,
    weights     jsonb NOT NULL,
    approved_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE feedback (
    id         bigserial PRIMARY KEY,
    job_id     uuid NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    decision   text NOT NULL CHECK (decision IN ('apply', 'save', 'skip')),
    reason     text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX feedback_created_at_idx ON feedback (created_at);

CREATE TABLE applications (
    id         bigserial PRIMARY KEY,
    job_id     uuid NOT NULL UNIQUE REFERENCES jobs (id) ON DELETE CASCADE,
    status     text NOT NULL DEFAULT 'draft'
               CHECK (status IN ('draft', 'sent', 'interview', 'offer', 'rejected')),
    applied_on date,
    notes      text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

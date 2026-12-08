-- Dijalankan sekali saat volume Postgres pertama kali dibuat.
-- Database utama (POSTGRES_DB) dibuat otomatis; di sini hanya database untuk n8n & Langfuse.
CREATE DATABASE n8n;
CREATE DATABASE langfuse;
-- Database khusus tes API, supaya tes tidak mengotori data asli.
CREATE DATABASE jobhunter_test;

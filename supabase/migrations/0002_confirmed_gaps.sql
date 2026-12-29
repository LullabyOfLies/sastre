-- Step 2: remember which missing keywords the CV's owner confirmed for a job.
alter table public.jobs add column confirmed_gaps jsonb not null default '[]'::jsonb;

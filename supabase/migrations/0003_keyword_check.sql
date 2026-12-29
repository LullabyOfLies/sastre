-- The keyword check: how many of the posting's keywords the base CV and the tailored version carry
-- in the posting's own wording. Shape: {"total": n, "base": n, "version": n, "reworded": ["..."]}.
alter table public.jobs add column if not exists keyword_check jsonb;

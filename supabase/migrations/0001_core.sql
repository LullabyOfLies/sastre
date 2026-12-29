-- Sastre core schema (step 1): allow list, CVs, jobs, private CV file bucket.
-- Every table has Row Level Security on. A signed-in user can only touch their own rows,
-- and only while their Google email is on the allow list.

create schema if not exists private;
grant usage on schema private to authenticated;

-- Who may use the app. No policies on purpose: only the project owner (dashboard / service key) can read or change it.
create table public.allowed_emails (
  email    text primary key check (email = lower(email)),
  note     text,
  added_at timestamptz not null default now()
);
alter table public.allowed_emails enable row level security;
revoke all on table public.allowed_emails from anon, authenticated;

-- True when the caller signed in with Google and their email is on the allow list.
create function private.is_allowed() returns boolean
language sql stable security definer set search_path = ''
as $$
  select coalesce((select auth.jwt()) -> 'app_metadata' -> 'providers', '[]'::jsonb) ? 'google'
     and exists (
       select 1 from public.allowed_emails a
       where a.email = lower(coalesce((select auth.jwt()) ->> 'email', ''))
     );
$$;
revoke all on function private.is_allowed() from public, anon;
grant execute on function private.is_allowed() to authenticated;

-- The front end asks this to choose between the app and the "not on the list" screen.
create function public.am_i_allowed() returns boolean
language sql stable security invoker set search_path = ''
as $$ select private.is_allowed(); $$;
revoke all on function public.am_i_allowed() from public, anon;
grant execute on function public.am_i_allowed() to authenticated;

create function private.touch_updated_at() returns trigger
language plpgsql set search_path = ''
as $$ begin new.updated_at := now(); return new; end; $$;

-- Jobs: one row per job link. The table the user sees.
create table public.jobs (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null default auth.uid() references auth.users (id) on delete cascade,
  title            text not null default '',
  company          text,
  website          text,
  url              text not null check (url ~* '^https?://' and length(url) <= 2000),
  status           text not null default 'saved'
                   check (status in ('saved','tailored','applied','interview','offer','rejected','closed')),
  processing       text not null default 'queued'
                   check (processing in ('queued','reading','needs_text','keywords_ready','failed')),
  description_text text check (length(description_text) <= 60000),
  tags             jsonb not null default '[]'::jsonb,
  match_score      numeric(5,2) check (match_score between 0 and 100),
  cv_version_id    uuid,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);
create index jobs_user_created_idx on public.jobs (user_id, created_at desc);

-- CVs: the base CV and every tailored version. Tailoring adds rows; it never overwrites one.
create table public.cvs (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null default auth.uid() references auth.users (id) on delete cascade,
  kind            text not null default 'base' check (kind in ('base','tailored')),
  label           text not null check (length(label) between 1 and 200),
  is_current_base boolean not null default false,
  file_path       text,
  file_name       text check (length(file_name) <= 255),
  file_type       text check (file_type in ('pdf','docx')),
  file_size       integer check (file_size between 1 and 5242880),
  content_text    text check (length(content_text) <= 200000),
  job_id          uuid references public.jobs (id) on delete set null,
  parent_cv_id    uuid references public.cvs (id) on delete set null,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  check (not is_current_base or kind = 'base')
);
create unique index cvs_one_current_base on public.cvs (user_id) where is_current_base;
create index cvs_user_created_idx on public.cvs (user_id, created_at desc);
create index cvs_job_idx on public.cvs (job_id);
create index cvs_parent_idx on public.cvs (parent_cv_id);

alter table public.jobs
  add constraint jobs_cv_version_fk foreign key (cv_version_id) references public.cvs (id) on delete set null;
create index jobs_cv_version_idx on public.jobs (cv_version_id);

create trigger jobs_touch before update on public.jobs for each row execute function private.touch_updated_at();
create trigger cvs_touch  before update on public.cvs  for each row execute function private.touch_updated_at();

-- Spam guard: at most 20 new job links per user in any 24 hours.
create function private.jobs_daily_cap() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  if (select count(*) from public.jobs j
      where j.user_id = new.user_id and j.created_at > now() - interval '24 hours') >= 20 then
    raise exception 'Daily limit reached: 20 job links in 24 hours.' using errcode = 'P0001';
  end if;
  return new;
end; $$;
create trigger jobs_daily_cap before insert on public.jobs for each row execute function private.jobs_daily_cap();

alter table public.jobs enable row level security;
alter table public.cvs  enable row level security;
revoke all on table public.jobs, public.cvs from anon;
grant select, insert, update, delete on table public.jobs, public.cvs to authenticated;

create policy jobs_select on public.jobs for select to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy jobs_insert on public.jobs for insert to authenticated
  with check (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy jobs_update on public.jobs for update to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()))
  with check (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy jobs_delete on public.jobs for delete to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));

create policy cvs_select on public.cvs for select to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy cvs_insert on public.cvs for insert to authenticated
  with check (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy cvs_update on public.cvs for update to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()))
  with check (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy cvs_delete on public.cvs for delete to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));

-- Save an uploaded file as the new base CV in one step. The previous base stays as an older version.
create function public.save_base_cv(p_file_path text, p_file_name text, p_file_type text, p_file_size integer)
returns public.cvs
language plpgsql security invoker set search_path = ''
as $$
declare
  v_uid uuid := (select auth.uid());
  v_row public.cvs;
begin
  if v_uid is null then raise exception 'Not signed in.'; end if;
  if split_part(p_file_path, '/', 1) <> v_uid::text then raise exception 'File is not in your folder.'; end if;
  update public.cvs set is_current_base = false where user_id = v_uid and is_current_base;
  insert into public.cvs (user_id, kind, label, is_current_base, file_path, file_name, file_type, file_size)
  values (v_uid, 'base', 'Base CV', true, p_file_path, p_file_name, p_file_type, p_file_size)
  returning * into v_row;
  return v_row;
end; $$;
revoke all on function public.save_base_cv(text, text, text, integer) from public, anon;
grant execute on function public.save_base_cv(text, text, text, integer) to authenticated;

-- Private bucket for CV files: 5 MB, PDF or Word only. Each user gets a folder named with their user id.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('cvs', 'cvs', false, 5242880,
        array['application/pdf', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document']);

create policy cv_files_insert on storage.objects for insert to authenticated
  with check (bucket_id = 'cvs' and (storage.foldername(name))[1] = (select auth.uid())::text and (select private.is_allowed()));
create policy cv_files_select on storage.objects for select to authenticated
  using (bucket_id = 'cvs' and (storage.foldername(name))[1] = (select auth.uid())::text and (select private.is_allowed()));
create policy cv_files_delete on storage.objects for delete to authenticated
  using (bucket_id = 'cvs' and (storage.foldername(name))[1] = (select auth.uid())::text and (select private.is_allowed()));
-- No update policy on purpose: a stored CV file is never overwritten.

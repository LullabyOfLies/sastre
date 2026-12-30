-- Keywords a user has confirmed as true for them. Sastre adds these to the first tailored version
-- of every later job, so the user is not asked for the same keyword twice. Unticking one removes it.
create table public.confirmed_keywords (
  user_id    uuid not null default auth.uid() references auth.users (id) on delete cascade,
  key        text not null check (char_length(key) between 1 and 80),
  label      text not null check (char_length(label) between 1 and 80),
  created_at timestamptz not null default now(),
  primary key (user_id, key)
);

-- Guard: at most 300 confirmed keywords per user.
create function private.confirmed_keywords_cap() returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  if (select count(*) from public.confirmed_keywords k where k.user_id = new.user_id) >= 300 then
    raise exception 'Limit reached: 300 confirmed keywords.' using errcode = 'P0001';
  end if;
  return new;
end; $$;
revoke all on function private.confirmed_keywords_cap() from public, anon, authenticated;
create trigger confirmed_keywords_cap before insert on public.confirmed_keywords
  for each row execute function private.confirmed_keywords_cap();

alter table public.confirmed_keywords enable row level security;
revoke all on table public.confirmed_keywords from anon;
grant select, insert, delete on table public.confirmed_keywords to authenticated;

create policy confirmed_keywords_select on public.confirmed_keywords for select to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy confirmed_keywords_insert on public.confirmed_keywords for insert to authenticated
  with check (user_id = (select auth.uid()) and (select private.is_allowed()));
create policy confirmed_keywords_delete on public.confirmed_keywords for delete to authenticated
  using (user_id = (select auth.uid()) and (select private.is_allowed()));

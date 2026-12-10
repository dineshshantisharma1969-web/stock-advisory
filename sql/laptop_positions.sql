-- Laptop positions. Safe to run more than once.
-- The office laptop upserts rows here (one row per book, symbol and entry date).
-- The research desk only reads this table. This script does not update or delete
-- paper_trades or ideas, and it does not weaken the append-only triggers on those tables.
--
-- Row level security is on and there is no public policy, same as the other desk tables.
-- The app and the laptop script must use the Supabase secret key, which bypasses RLS.
-- Bump updated_at to now() on every upsert so the desk can see when a row last changed.

create table if not exists public.laptop_positions (
    book text not null,
    symbol text not null,
    entry_date date not null,
    side text not null check (side in ('long', 'short')),
    qty numeric not null,
    entry numeric not null,
    stop numeric,
    target numeric,
    status text not null default 'open' check (status in ('open', 'closed')),
    exit_price numeric,
    exit_date date,
    realised_pnl numeric,
    note text,
    updated_at timestamptz default now(),
    primary key (book, symbol, entry_date)
);

comment on table public.laptop_positions is
    'Positions the office laptop upserts. The desk only reads them. paper_trades and ideas stay append-only.';

alter table public.laptop_positions enable row level security;

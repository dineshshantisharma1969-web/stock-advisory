-- Chris swing paper book. Safe to run more than once.
-- Stores the display-only indicator snapshot in paper_trades.entry_context,
-- which is written only when a new trade is inserted.
-- Does not update or delete paper_trades or ideas, and does not change
-- the append-only triggers on those tables.

alter table public.paper_trades
    add column if not exists entry_context jsonb;

comment on column public.paper_trades.entry_context is
    'Entry snapshot copied at INSERT, including Chris swing indicator readings. Those readings are display-only.';

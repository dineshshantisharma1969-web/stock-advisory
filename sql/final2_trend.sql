-- Paper trading only. Safe to run more than once.
-- Does not change entries, exits or size, and does not weaken the append-only
-- triggers already on the idea book and on paper_trades. This script never
-- updates or deletes a row in those tables.

-- Columns copied onto a new paper trade at INSERT time. Existing rows stay null.
alter table public.paper_trades
    add column if not exists final2_trend_ok boolean;

alter table public.paper_trades
    add column if not exists final2_trend_note text;

alter table public.paper_trades
    add column if not exists entry_context jsonb;

comment on column public.paper_trades.final2_trend_ok is
    'Final2 trend tag at the signal close, set only when the trade row is inserted. Null on older rows.';

comment on column public.paper_trades.final2_trend_note is
    'One-line reason for the Final2 trend tag, for example VIX high, NIFTY not in up phase, or below 200-DMA.';

comment on column public.paper_trades.entry_context is
    'Entry snapshot copied at INSERT. Later fills (older trades, the open gap) go to paper_entry_journal, not an update of this row.';

-- Separate journal. Insert and upsert live here so paper_trades can stay append-only.
-- No append-only trigger on this table: the open gap is filled with an upsert after the entry day.
create table if not exists public.paper_entry_journal (
    trade_id bigint primary key,
    entry_context jsonb not null,
    saved_at timestamptz not null default now()
);

comment on table public.paper_entry_journal is
    'Entry conditions keyed by paper_trades.id. Not append-only. paper_trades and ideas are never updated from here.';

alter table public.paper_entry_journal enable row level security;

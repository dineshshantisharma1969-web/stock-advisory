-- Paper trading only.
-- Stores the display tag on new pullback-book (fwd-dip) trades so OK and not-OK
-- results can be compared later. It does not change entries, exits or size.
-- Safe to run more than once. The app still places the same trades before this is run.

alter table public.paper_trades
    add column if not exists final2_trend_ok boolean;

alter table public.paper_trades
    add column if not exists final2_trend_note text;

comment on column public.paper_trades.final2_trend_ok is
    'Final2 trend tag at the signal close: Nifty up phase, India VIX calm, stock above its 200-day average. Null before the tag existed, and on books other than fwd-dip.';

comment on column public.paper_trades.final2_trend_note is
    'One-line reason for the Final2 trend tag, for example VIX high, NIFTY not in up phase, or below 200-DMA.';

-- Entry-condition journal. One snapshot per trade (both paper books and manual rows).
-- Safe to run again. The app still saves the trade if this column is not there yet.

alter table public.paper_trades
    add column if not exists entry_context jsonb;

comment on column public.paper_trades.entry_context is
    'Conditions at entry: Nifty phase, India VIX, Final2 trend tag, DMA, RSI, ATR%, volume versus the 20-day average, relative strength, sector, weekday, gap at the open, book and strategy. Null when it could not be saved. Does not affect entries, exits or size.';

# src/tradingbot/backtest/simulator.py
"""Çoklu hisse portföy ve emir icra simülatörü (Faz 3, saf çekirdek).

Kurallar (v1.1 §7 & Faz 3):
- Ağ, SQLite, YAML ve sistem saati yoktur; yalnızca DataFrame ve BacktestConfig alır.
- Yalnızca long (açığa satış yok); hisse başına en fazla 1 açık pozisyon; ortak nakit havuzu.
- Look-ahead bias yasağı: Gün T kapanışındaki sinyal en erken T+1 açılışında icra edilir;
  giriş ATR'si sinyal günü (T) kapanışında bilinen ATR'dir.
- Hayalet mum (tradable=False) ve BIST tavan/taban kilitlenmesi emri erteler;
  hayalet mum kapanışı portföy değerlemesine (mark-to-market) girmez.
- Maliyetsiz (gross) ve maliyetli (net: komisyon + kayma) karşılaştırma için config
  parametreleriyle deterministik çalışır.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from tradingbot.config import BacktestConfig

REQUIRED_MARKET_COLS = (
    "symbol",
    "trade_date",
    "open",
    "high",
    "low",
    "close",
    "atr14",
    "is_valid",
    "tradable",
)
REQUIRED_SIGNAL_COLS = ("symbol", "trade_date", "action")

EXIT_SIGNAL = "sat_sinyali"
EXIT_TIME = "zaman_cikisi"
EXIT_ATR_STOP = "atr_stop"
EXIT_ATR_TRAIL = "atr_trailing_stop"
EXIT_END_OF_DATA = "donem_sonu"


@dataclass
class _OpenPosition:
    symbol: str
    entry_date: str
    raw_entry_price: float    # Kayma öncesi ham açılış fiyatı
    entry_price: float        # Kayma dahil efektif alış fiyatı
    qty: float
    entry_commission: float
    entry_atr: float
    initial_stop: float
    active_stop: float
    highest_close: float
    holding_days: int = 0     # Açılış günü dahil tradable işlem günü sayacı


@dataclass(frozen=True)
class TradeRecord:
    symbol: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    qty: float
    gross_pnl: float
    total_cost: float
    net_pnl: float
    return_pct: float
    holding_days: int
    exit_reason: str


@dataclass(frozen=True)
class SimulationResult:
    equity_curve: pd.DataFrame   # trade_date, cash, market_value, equity, open_positions
    trades: pd.DataFrame         # TradeRecord sütunları
    skipped_events: list[str] = field(default_factory=list)
    total_cash_yield: float = 0.0


def _is_limit_locked_up(
    o: float, h: float, lo: float, prev_close: float | None, limit: float, tol: float
) -> bool:
    """Açılışta tavan kilitlenmesi: tek fiyat (O=H=L) ve tavan marjı sınırında."""
    if prev_close is None or not math.isfinite(prev_close) or prev_close <= 0.0:
        return False
    flat_bar = math.isclose(o, h, rel_tol=1e-9) and math.isclose(h, lo, rel_tol=1e-9)
    if not flat_bar:
        return False
    ceiling = prev_close * (1.0 + limit - tol)
    return o >= ceiling


def _is_limit_locked_down(
    o: float, h: float, lo: float, prev_close: float | None, limit: float, tol: float
) -> bool:
    """Açılışta taban kilitlenmesi: tek fiyat (O=H=L) ve taban marjı sınırında."""
    if prev_close is None or not math.isfinite(prev_close) or prev_close <= 0.0:
        return False
    flat_bar = math.isclose(o, h, rel_tol=1e-9) and math.isclose(h, lo, rel_tol=1e-9)
    if not flat_bar:
        return False
    floor_px = prev_close * (1.0 - limit + tol)
    return o <= floor_px


def _validate_inputs(features: pd.DataFrame, signals: pd.DataFrame) -> pd.DataFrame:
    if features is None or signals is None:
        raise ValueError("features ve signals None olamaz")

    miss_f = [c for c in REQUIRED_MARKET_COLS if c not in features.columns]
    if miss_f:
        raise ValueError(f"features içinde eksik sütunlar: {miss_f}")

    miss_s = [c for c in REQUIRED_SIGNAL_COLS if c not in signals.columns]
    if miss_s:
        raise ValueError(f"signals içinde eksik sütunlar: {miss_s}")

    if features.empty:
        return pd.DataFrame(columns=[*REQUIRED_MARKET_COLS, "action"])

    f = features[list(REQUIRED_MARKET_COLS)].copy()
    s = signals[list(REQUIRED_SIGNAL_COLS)].copy()

    f["trade_date"] = pd.to_datetime(f["trade_date"]).dt.strftime("%Y-%m-%d")
    s["trade_date"] = pd.to_datetime(s["trade_date"]).dt.strftime("%Y-%m-%d")

    if f.duplicated(subset=["symbol", "trade_date"]).any():
        raise ValueError("features içinde mükerrer (symbol, trade_date) kaydı var")
    if s.duplicated(subset=["symbol", "trade_date"]).any():
        raise ValueError("signals içinde mükerrer (symbol, trade_date) kaydı var")

    merged = pd.merge(f, s, on=["symbol", "trade_date"], how="inner")
    if len(merged) != len(f):
        raise ValueError(
            f"features ({len(f)}) ile signals ({len(s)}) satırları birebir eşleşmiyor ({len(merged)})"
        )
    return merged.sort_values(["trade_date", "symbol"], kind="mergesort").reset_index(drop=True)


def run_simulation(
    features: pd.DataFrame,
    signals: pd.DataFrame,
    config: BacktestConfig | None = None,
) -> SimulationResult:
    """Çoklu hisse günlük portföy simülasyonunu çalıştırır (saf fonksiyon)."""
    cfg = config if config is not None else BacktestConfig()
    board = _validate_inputs(features, signals)

    trade_cols = [
        "symbol", "entry_date", "exit_date", "entry_price", "exit_price",
        "qty", "gross_pnl", "total_cost", "net_pnl", "return_pct",
        "holding_days", "exit_reason",
    ]
    eq_cols = ["trade_date", "cash", "market_value", "equity", "open_positions"]

    if board.empty:
        return SimulationResult(
            equity_curve=pd.DataFrame(columns=eq_cols),
            trades=pd.DataFrame(columns=trade_cols),
            total_cash_yield=0.0,
        )

    comm_rate = cfg.commission_rate
    slip_rate = cfg.slippage_rate
    idle_annual_rate = cfg.effective_idle_cash_rate_annual
    idle_daily_rate = (
        (1.0 + idle_annual_rate) ** (1.0 / float(cfg.trading_days_per_year)) - 1.0
        if idle_annual_rate > 0.0
        else 0.0
    )

    cash = float(cfg.initial_capital)
    total_cash_yield = 0.0
    positions: dict[str, _OpenPosition] = {}
    pending_buys: dict[str, float] = {}     # symbol -> sinyal günü (T) atr14 değeri
    pending_sells: dict[str, str] = {}      # symbol -> exit_reason
    last_known_close: dict[str, float] = {}
    last_tradable_date: dict[str, str] = {}
    prev_tradable_close: dict[str, float] = {}

    closed_trades: list[TradeRecord] = []
    equity_rows: list[dict[str, object]] = []
    skipped_events: list[str] = []

    all_dates = sorted(board["trade_date"].unique())
    last_date = all_dates[-1]

    def _close_position(
        pos: _OpenPosition,
        exit_date: str,
        raw_exit_px: float,
        reason: str,
    ) -> None:
        nonlocal cash
        eff_exit_px = raw_exit_px * (1.0 - slip_rate)
        gross_proceeds = pos.qty * eff_exit_px
        exit_comm = gross_proceeds * comm_rate
        net_proceeds = gross_proceeds - exit_comm
        cash += net_proceeds

        gross_pnl = (raw_exit_px - pos.raw_entry_price) * pos.qty
        slippage_cost = (
            (pos.entry_price - pos.raw_entry_price) + (raw_exit_px - eff_exit_px)
        ) * pos.qty
        total_cost = pos.entry_commission + exit_comm + slippage_cost
        net_pnl = gross_pnl - total_cost
        cost_basis = pos.entry_price * pos.qty + pos.entry_commission
        ret_pct = net_pnl / cost_basis if cost_basis > 0.0 else 0.0

        closed_trades.append(
            TradeRecord(
                symbol=pos.symbol,
                entry_date=pos.entry_date,
                exit_date=exit_date,
                entry_price=pos.entry_price,
                exit_price=eff_exit_px,
                qty=pos.qty,
                gross_pnl=gross_pnl,
                total_cost=total_cost,
                net_pnl=net_pnl,
                return_pct=ret_pct,
                holding_days=pos.holding_days,
                exit_reason=reason,
            )
        )

    for day_idx, (day_str, day_df) in enumerate(board.groupby("trade_date", sort=True)):
        day_rows = {str(r.symbol): r for r in day_df.itertuples(index=False)}

        # 1) Zaman çıkışı kontrolü (H işlem günü dolan pozisyonlar sabah açılışta çıkar)
        for sym, pos in list(positions.items()):
            if sym not in pending_sells and pos.holding_days >= cfg.max_holding_days:
                pending_sells[sym] = EXIT_TIME

        # 2) SABAH AÇILIŞ: Bekleyen SATIŞ emirleri
        for sym in sorted(list(pending_sells.keys())):
            if sym not in positions:
                pending_sells.pop(sym, None)
                continue
            row = day_rows.get(sym)
            if row is None or not bool(row.tradable):
                skipped_events.append(f"{day_str} {sym}: satis_ertelendi_tradable_false")
                continue

            o, h, lo = float(row.open), float(row.high), float(row.low)
            if not (math.isfinite(o) and o > 0.0):
                skipped_events.append(f"{day_str} {sym}: satis_ertelendi_gecersiz_acilis")
                continue

            prev_c = prev_tradable_close.get(sym)
            if _is_limit_locked_down(o, h, lo, prev_c, cfg.bist_daily_limit, cfg.limit_lock_tol):
                skipped_events.append(f"{day_str} {sym}: satis_ertelendi_taban_kilitli")
                continue

            pos = positions.pop(sym)
            reason = pending_sells.pop(sym)
            _close_position(pos, day_str, o, reason)

        # 3) SABAH AÇILIŞ: Bekleyen ALIŞ emirleri (eşit ağırlıklı nakit dağıtımı)
        executable_buys: list[str] = []
        for sym in sorted(list(pending_buys.keys())):
            if sym in positions:
                pending_buys.pop(sym, None)
                continue
            row = day_rows.get(sym)
            if row is None or not bool(row.tradable):
                skipped_events.append(f"{day_str} {sym}: alis_ertelendi_tradable_false")
                continue

            o, h, lo = float(row.open), float(row.high), float(row.low)
            if not (math.isfinite(o) and o > 0.0):
                pending_buys.pop(sym, None)
                skipped_events.append(f"{day_str} {sym}: alis_iptal_gecersiz_acilis")
                continue

            prev_c = prev_tradable_close.get(sym)
            if _is_limit_locked_up(o, h, lo, prev_c, cfg.bist_daily_limit, cfg.limit_lock_tol):
                skipped_events.append(f"{day_str} {sym}: alis_ertelendi_tavan_kilitli")
                continue

            signal_atr = pending_buys[sym]
            if not math.isfinite(signal_atr) or signal_atr <= 0.0:
                pending_buys.pop(sym, None)
                skipped_events.append(f"{day_str} {sym}: alis_iptal_gecersiz_atr")
                continue

            executable_buys.append(sym)

        free_slots = max(0, cfg.max_positions - len(positions))
        if free_slots == 0 and executable_buys:
            for sym in executable_buys:
                pending_buys.pop(sym, None)
                skipped_events.append(f"{day_str} {sym}: alis_iptal_maks_pozisyon_dolu")
            executable_buys = []

        selected_buys = executable_buys[:free_slots]
        for sym in executable_buys[free_slots:]:
            pending_buys.pop(sym, None)
            skipped_events.append(f"{day_str} {sym}: alis_iptal_slot_yetersiz")

        if selected_buys and cash > 0.0:
            # Eşit ağırlık: mevcut nakit kalan boş slot sayısına bölünür
            per_slot_budget = cash / float(free_slots)
            for sym in selected_buys:
                signal_atr = pending_buys.pop(sym)
                row = day_rows[sym]
                o = float(row.open)

                eff_entry_px = o * (1.0 + slip_rate)
                unit_total_cost = eff_entry_px * (1.0 + comm_rate)
                if unit_total_cost <= 0.0 or per_slot_budget <= 0.0:
                    continue

                qty = per_slot_budget / unit_total_cost
                entry_comm = qty * eff_entry_px * comm_rate
                total_outflow = qty * eff_entry_px + entry_comm
                if total_outflow > cash + 1e-9:
                    continue

                cash = max(0.0, cash - total_outflow)
                init_stop = max(0.0, eff_entry_px - cfg.atr_stop_mult * signal_atr)
                positions[sym] = _OpenPosition(
                    symbol=sym,
                    entry_date=day_str,
                    raw_entry_price=o,
                    entry_price=eff_entry_px,
                    qty=qty,
                    entry_commission=entry_comm,
                    entry_atr=signal_atr,
                    initial_stop=init_stop,
                    active_stop=init_stop,
                    highest_close=eff_entry_px,
                    holding_days=0,
                )

        # 4) GÜN İÇİ / KAPANIŞ: Açık pozisyonlarda ATR stop-loss & trailing stop
        for sym in sorted(list(positions.keys())):
            pos = positions[sym]
            row = day_rows.get(sym)
            if row is None or not bool(row.tradable):
                continue

            pos.holding_days += 1
            o, h, lo, c = float(row.open), float(row.high), float(row.low), float(row.close)
            prev_c = prev_tradable_close.get(sym)

            if lo <= pos.active_stop:
                # Taban kilitli günde stop da gerçekleşemez; ertesi güne kalır
                if _is_limit_locked_down(o, h, lo, prev_c, cfg.bist_daily_limit, cfg.limit_lock_tol):
                    skipped_events.append(f"{day_str} {sym}: stop_ertelendi_taban_kilitli")
                else:
                    # Açılış stop'un altındaysa (gap-down) açılıştan, değilse stop seviyesinden dolum
                    fill_px = min(o, pos.active_stop)
                    reason = (
                        EXIT_ATR_TRAIL
                        if (cfg.use_trailing_stop and pos.active_stop > pos.initial_stop)
                        else EXIT_ATR_STOP
                    )
                    positions.pop(sym)
                    pending_sells.pop(sym, None)
                    _close_position(pos, day_str, fill_px, reason)
                    continue

            # Stop tetiklenmediyse trailing stop'u yukarı güncelle
            if cfg.use_trailing_stop and math.isfinite(c) and c > 0.0:
                pos.highest_close = max(pos.highest_close, c)
                raw_atr = float(row.atr14) if row.atr14 is not None else math.nan
                atr_now = raw_atr if (math.isfinite(raw_atr) and raw_atr > 0.0) else pos.entry_atr
                if atr_now > 0.0:
                    candidate_stop = pos.highest_close - cfg.atr_trail_mult * atr_now
                    pos.active_stop = max(pos.active_stop, candidate_stop)

        # 5) GÜN SONU DEĞERLEME VE ERTESİ GÜN SİNYAL KUYRUĞU
        for sym, row in day_rows.items():
            is_tradable = bool(row.tradable)
            c_val = float(row.close)
            if is_tradable and math.isfinite(c_val) and c_val > 0.0:
                last_known_close[sym] = c_val
                last_tradable_date[sym] = day_str
                prev_tradable_close[sym] = c_val

            if not (bool(row.is_valid) and is_tradable):
                continue

            act = str(row.action).strip().upper()
            if act == "SAT":
                pending_buys.pop(sym, None)
                if sym in positions and sym not in pending_sells:
                    pending_sells[sym] = EXIT_SIGNAL
            elif act == "AL":
                if sym not in positions and sym not in pending_sells:
                    atr_val = float(row.atr14) if row.atr14 is not None else math.nan
                    if not math.isfinite(atr_val) or atr_val <= 0.0:
                        skipped_events.append(f"{day_str} {sym}: alis_iptal_gecersiz_atr")
                        continue
                    pending_buys[sym] = atr_val

        # Boşta kalan nakde gecelik/günlük risksiz getiri (PPF / repo) işlet
        if day_idx > 0 and idle_daily_rate > 0.0 and cash > 0.0:
            cash_interest = cash * idle_daily_rate
            cash += cash_interest
            total_cash_yield += cash_interest

        mkt_val = sum(
            pos.qty * last_known_close.get(sym, pos.entry_price)
            for sym, pos in positions.items()
        )
        equity_rows.append(
            {
                "trade_date": day_str,
                "cash": cash,
                "market_value": mkt_val,
                "equity": cash + mkt_val,
                "open_positions": len(positions),
            }
        )

    # 6) Dönem sonunda hâlâ açık kalan pozisyonları son tradable kapanıştan kapat
    if positions:
        for sym in sorted(list(positions.keys())):
            pos = positions.pop(sym)
            final_px = last_known_close.get(sym, pos.entry_price)
            final_exit_date = last_tradable_date.get(sym, last_date)
            _close_position(pos, final_exit_date, final_px, EXIT_END_OF_DATA)
        if equity_rows:
            equity_rows[-1]["cash"] = cash
            equity_rows[-1]["market_value"] = 0.0
            equity_rows[-1]["equity"] = cash
            equity_rows[-1]["open_positions"] = 0

    trades_df = pd.DataFrame([t.__dict__ for t in closed_trades], columns=trade_cols)
    equity_df = pd.DataFrame(equity_rows, columns=eq_cols)
    return SimulationResult(
        equity_curve=equity_df,
        trades=trades_df,
        skipped_events=skipped_events,
        total_cash_yield=total_cash_yield,
    )
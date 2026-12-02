import asyncio
import pytest

from rocketpass_mfp_executor import (
    RocketPassMFPConfig,
    RocketPassMFPExecutor,
    RocketPassMath,
)


def test_vote40_signal_bullish_bearish_tie_and_filters():
    bull_candles = [(100.0, 101.0)] * 25 + [(101.0, 100.0)] * 13 + [(100.0, 100.0)] * 2
    assert RocketPassMath.vote_signal(bull_candles, "AUTO", 40) == 1
    assert RocketPassMath.vote_signal(bull_candles, "LONG", 40) == 1
    assert RocketPassMath.vote_signal(bull_candles, "SHORT", 40) == 0

    bear_candles = [(101.0, 100.0)] * 24 + [(100.0, 101.0)] * 16
    assert RocketPassMath.vote_signal(bear_candles, "AUTO", 40) == -1
    assert RocketPassMath.vote_signal(bear_candles, "SHORT", 40) == -1
    assert RocketPassMath.vote_signal(bear_candles, "LONG", 40) == 0

    tie_candles = [(100.0, 101.0)] * 20 + [(101.0, 100.0)] * 20
    assert RocketPassMath.vote_signal(tie_candles, "AUTO", 40) == 0

    # Warmup incomplete
    assert RocketPassMath.vote_signal(bull_candles[:39], "AUTO", 40) == 0


def test_auto_mode_grid_fill_recalculates_global_sl_tp_and_closes_at_target():
    async def _run():
        cfg = RocketPassMFPConfig(
            symbol="BTC",
            mode="AUTO",
            env="dry_run",
            trend_period=10,
            initial_usd=10000.0,
            sl_usd=200.0,
            tp_usd=150.0,
            limit_count=3,
            stop_count=3,
            use_break_even=False,
        )
        ex = RocketPassMFPExecutor(cfg)
        bull = [(100.0, 101.0)] * 7 + [(101.0, 100.0)] * 3

        # 1. Auto entry at 100,000 -> qty = 0.1 BTC, SL = 98,000, TP = 101,500
        r1 = await ex.on_price_tick(100000.0, bull)
        assert r1["action"] == "opened"
        assert ex.basket.side == 1
        assert ex.basket.total_size == pytest.approx(0.1)
        assert ex.basket.current_sl_price == pytest.approx(98000.0)
        assert ex.basket.current_tp_price == pytest.approx(101500.0)
        assert len(ex.basket.grid_orders) == 6  # 3 Limits + 3 Stops

        # 2. Price drops to first Contra Limit (99,500) -> fills 0.1 BTC, total = 0.2 BTC, avg = 99,750
        # Global SL tightens to 99,750 - 200/0.2 = 98,750; Global TP tightens to 99,750 + 150/0.2 = 100,500
        r2 = await ex.on_price_tick(99500.0)
        assert r2["action"] == "managing"
        assert ex.basket.total_size == pytest.approx(0.2)
        assert ex.basket.avg_price == pytest.approx(99750.0)
        assert ex.basket.current_sl_price == pytest.approx(98750.0)
        assert ex.basket.current_tp_price == pytest.approx(100500.0)

        # 3. Price rebounds to 100,500 -> fills RS_1 on the way up, tightens TP, closes basket for ~$150 and cancels remaining grid
        r3 = await ex.on_price_tick(100500.0)
        assert r3["action"] == "closed"
        assert r3["reason"] == "TP"
        assert r3["pnl_usd"] == pytest.approx(150.0, abs=0.5)
        assert not ex.basket.active
        assert all(o.status in ("filled", "cancelled") for o in ex.basket.grid_orders.values())

    asyncio.run(_run())


def test_semi_auto_mode_manual_entry_break_even_cancels_contra_limits_and_keeps_stops():
    async def _run():
        cfg = RocketPassMFPConfig(
            symbol="BTC",
            mode="SEMI_AUTO",
            env="dry_run",
            trend_period=10,
            initial_usd=10000.0,
            sl_usd=200.0,
            tp_usd=200.0,
            limit_count=3,
            stop_count=2,
            use_break_even=True,
            be_trigger_pct=50.0,
            be_buffer_ticks=5,
            use_fixed_tp=True,
        )
        ex = RocketPassMFPExecutor(cfg)
        bull = [(100.0, 101.0)] * 10

        # In SEMI_AUTO, Vote40 signal does NOT auto-open
        r0 = await ex.on_price_tick(100000.0, bull)
        assert r0["action"] == "idle"
        assert not ex.basket.active

        # Trader opens manually (or via SemiAuto Buy button) -> takes control & deploys grid
        await ex.open_basket(side=1, current_price=100000.0, manual_position_id="manual-pos-1", existing_size=0.1)
        assert ex.basket.active
        assert ex.basket.initial_tp_price == pytest.approx(102000.0)

        # Price moves past +50% of new avg->TP distance (101,200): fills RS_1, triggers BE, cancels all 3 Contra Limits, moves SL to avg + 5*0.1
        r1 = await ex.on_price_tick(101200.0)
        assert ex.basket.be_triggered is True
        assert ex.basket.current_tp_price == pytest.approx(102000.0)  # Fixed TP preserved!
        assert ex.basket.current_sl_price > ex.basket.avg_price  # SL moved above avg entry (BE + buffer)
        for o in ex.basket.grid_orders.values():
            if o.kind == "LIMIT":
                assert o.status == "cancelled"

        # Price pulls back to BE SL -> closes at BE (small profit from buffer) and cancels remaining Favor Stops
        r2 = await ex.on_price_tick(ex.basket.current_sl_price)
        assert r2["action"] == "closed"
        assert r2["reason"] == "BE"
        assert r2["pnl_usd"] >= 0.0

    asyncio.run(_run())


def test_live_mfp_public_catalog_metadata_sync():
    async def _run():
        cfg = RocketPassMFPConfig(symbol="BTC", env="dry_run")
        ex = RocketPassMFPExecutor(cfg)
        try:
            market = await ex.sync_market_metadata()
            assert market["market_id"]
            assert market["tick_size"] > 0
            assert market["size_step"] > 0
            assert market["min_size"] > 0
        finally:
            await ex.close()

    asyncio.run(_run())

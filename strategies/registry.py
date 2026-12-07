"""
Strategy Registry & Modular Plugin Dispatcher.
Manages registered quantitative strategy plugins and evaluates market evidence bundles.
"""

from typing import List, Dict, Any, Type
from strategies.base import BaseStrategy, StrategySignal

# System Architecture v5 — New Strategies (28, 29, 30)
from strategies.williams_r_bounce import WilliamsRBounceStrategy              # New 28
from strategies.fiftytwo_week_high_breakout import FiftyTwoWeekHighBreakoutStrategy  # New 29
from strategies.canslim_growth_momentum import CANSLIMGrowthMomentumStrategy  # New 30
from strategies.tori_trades_trendline import ToriTradesTrendlineStrategy      # New 31: Tori Trades Trendline (Bounce & Breakout)
from strategies.mtf_swing_scanx_dhan import MTFSwingScanXDhanStrategy          # New 32: MTF Swing Trading Strategy (ScanX + Dhan)

# System Architecture v6 — High-Alpha Quantitative & Market-Lab Extensions (23 Swing Setups + Triple RSI)
from strategies.triple_rsi import TripleRSIStrategy                            # Triple RSI 90% Win-Rate Strategy
from strategies.market_lab_setups import (                                     # Market-Lab Complete Swing Suite
    ConnorsRSI2DipStrategy,
    VolatilitySqueezeBreakStrategy,
    PocketPivotStrategy,
    RSLeaderDipStrategy,
    SupertrendFlipStrategy,
    Breakout20Strategy,
    TurtleBreakout55Strategy,
    Breakout52WkVolStrategy,
    Pullback20EMAStrategy,
    Pullback50SMAStrategy,
    ThreeDownDaysStrategy,
    LowerBollingerBandStrategy,
    NR7BreakoutStrategy,
    InsideDayBreakoutStrategy,
    BullFlagBreakoutStrategy,
    EMA20SMA50CrossStrategy,
    GoldenCrossStrategy,
    MACDCrossStrategy,
    ADXTrendDipStrategy,
    BullishEngulfingEMAStrategy,
    HammerMAStrategy,
    GapAndGoStrategy,
    VCPTighteningBreakStrategy
)

# Baseline Institutional Swing & Position Engines
from strategies.minervini_vcp import MinerviniVCPStrategy
from strategies.weinstein_stage2 import WeinsteinStage2Strategy
from strategies.holy_grail import RaschkeHolyGrailStrategy
from strategies.turtle_soup import TurtleSoupStrategy
from strategies.academic_orb import AcademicORBStrategy
from strategies.smc_orderblock import SMCOrderBlockStrategy
from strategies.quality_compounder import QualityCompounderStrategy
from strategies.trademoves_orb import TradeMovesORBStrategy
from strategies.darvas_box import DarvasBoxStrategy
from strategies.coffee_can import CoffeeCanStrategy
from strategies.trend_pullback import TrendPullbackStrategy
from strategies.rsi_oversold_bounce import RSIOversoldBounceStrategy
from strategies.wealth_star_10ema import WealthStar10EMAStrategy

# System Architecture v3 & v4 Core Strategy Plugins
from strategies.crs_momentum import CRSMomentumStrategy                      # Core 1
from strategies.bulltrack_3_green_lights import BullTrack3GreenLightsStrategy # Core 2
from strategies.bhanushali_44sma import Bhanushali44SMAStrategy              # Core 3
from strategies.thakkar_trend_breakout import ThakkarTrendBreakoutStrategy    # Core 4
from strategies.trend_short_20ema import TrendShort20EMAStrategy              # Core 5
from strategies.himanshu_market_leaders import HimanshuMarketLeadersStrategy  # Core 6
from strategies.crowd_trap_mss import CrowdTrapMSSStrategy                    # Core 7
from strategies.inside_bar_fakeout import InsideBarFakeoutStrategy            # Core 8
from strategies.delivery_trend_315 import DeliveryTrend315Strategy            # Core 9
from strategies.weekly_support_dryup import WeeklySupportDryUpStrategy        # Core 10
from strategies.kiss_heikin_ashi_55 import KISSHeikinAshi55Strategy          # Core 11
from strategies.trendline_pullback import TrendlinePullbackStrategy            # Core 12
from strategies.donchian_20_atr import Donchian20ATRStrategy                  # Core 13
# MinerviniVCPStrategy (Core 14 imported above)
from strategies.hiren_vcp_10ema import HirenVCP10EMAStrategy                  # Core 15
from strategies.classical_setups import ClassicalSetupsStrategy                # Core 16
from strategies.bharat_trader_rs_zeroline import BharatTraderRSZeroLineStrategy # Core 17


class StrategyRegistry:
    """Registry maintaining active quantitative strategy plugins."""

    def __init__(self):
        self._strategies: List[BaseStrategy] = []
        self._register_default_strategies()

    def _register_default_strategies(self):
        """Register the System Architecture v4 + v5 Core Strategy Engines + Institutional Baselines (30 total)."""
        # 17 Core Strategies from System Architecture v3/v4
        self.register(CRSMomentumStrategy())               # Core 1: ScanX + CRS Momentum
        self.register(BullTrack3GreenLightsStrategy())      # Core 2: BullTrack 3 Green Lights
        self.register(Bhanushali44SMAStrategy())           # Core 3: Siddharth Bhanushali 44 SMA
        self.register(ThakkarTrendBreakoutStrategy())       # Core 4: Vijay Thakkar Trend Breakout
        self.register(TrendShort20EMAStrategy())           # Core 5: Trend Short 20 EMA Squeeze
        self.register(HimanshuMarketLeadersStrategy())     # Core 6: Himanshu 5 Entry Methods
        self.register(CrowdTrapMSSStrategy())               # Core 7: Multi-Timeframe Crowd Trap & MSS
        self.register(InsideBarFakeoutStrategy())           # Core 8: 2-Week Inside Bar Fakeout
        self.register(DeliveryTrend315Strategy())           # Core 9: 3:15 PM Delivery & SuperTrend
        self.register(WeeklySupportDryUpStrategy())         # Core 10: Weekly Support Retest Dry-Up
        self.register(KISSHeikinAshi55Strategy())           # Core 11: Animesh K KISS 55 EMA Channel
        self.register(TrendlinePullbackStrategy())         # Core 12: Trendline Pullback & 6-Questions
        self.register(Donchian20ATRStrategy())             # Core 13: Donchian 20 Breakout + 2.5x ATR
        self.register(MinerviniVCPStrategy())              # Core 14: Minervini Stage 2 VCP
        self.register(HirenVCP10EMAStrategy())             # Core 15: Hiren VCP & 10 EMA 3-Part Exit
        self.register(ClassicalSetupsStrategy())           # Core 16: Classical Setups (PEAD/BB/RSI)
        self.register(BharatTraderRSZeroLineStrategy())    # Core 17: Bharat Trader RS Zero-Line Strategy

        # System Architecture v5 — 3 New Research-Backed Strategies + Tori Trades Trendline
        self.register(WilliamsRBounceStrategy())           # New 28: Larry Williams %R Oversold Bounce
        self.register(FiftyTwoWeekHighBreakoutStrategy())  # New 29: 52-Week High Momentum Breakout
        self.register(CANSLIMGrowthMomentumStrategy())     # New 30: O'Neil CANSLIM NSE Growth Momentum
        self.register(ToriTradesTrendlineStrategy())       # New 31: Tori Trades Trendline (Bounce & Breakout)
        self.register(MTFSwingScanXDhanStrategy())         # New 32: MTF Swing Trading Strategy (ScanX + Dhan)

        # System Architecture v6 — Market-Lab Complete 23 Swing Suite + Triple RSI (24 Total)
        self.register(TripleRSIStrategy())                 # Triple RSI 90% Win-Rate Strategy
        self.register(ConnorsRSI2DipStrategy())            # Market-Lab Connors RSI(2) Dip
        self.register(VolatilitySqueezeBreakStrategy())    # Market-Lab Volatility Squeeze Breakout
        self.register(PocketPivotStrategy())               # Market-Lab Pocket Pivot Accumulation
        self.register(RSLeaderDipStrategy())               # Market-Lab RS Leader Dip-Buy
        self.register(SupertrendFlipStrategy())            # Market-Lab Supertrend Direction Flip
        self.register(Breakout20Strategy())                # Market-Lab 20-Day Breakout
        self.register(TurtleBreakout55Strategy())          # Market-Lab 55-Day Turtle Breakout
        self.register(Breakout52WkVolStrategy())           # Market-Lab 52-Week High Volume Breakout
        self.register(Pullback20EMAStrategy())             # Market-Lab Pullback to 20 EMA
        self.register(Pullback50SMAStrategy())             # Market-Lab Pullback to 50 SMA
        self.register(ThreeDownDaysStrategy())             # Market-Lab 3 Down Days in Uptrend
        self.register(LowerBollingerBandStrategy())        # Market-Lab Close under Lower Bollinger
        self.register(NR7BreakoutStrategy())               # Market-Lab NR7 Narrow Range Breakout
        self.register(InsideDayBreakoutStrategy())         # Market-Lab Inside-Day Breakout
        self.register(BullFlagBreakoutStrategy())          # Market-Lab Bull Flag Breakout
        self.register(EMA20SMA50CrossStrategy())           # Market-Lab EMA20 / SMA50 Cross
        self.register(GoldenCrossStrategy())               # Market-Lab Golden Cross (50/200)
        self.register(MACDCrossStrategy())                 # Market-Lab MACD Cross > 0
        self.register(ADXTrendDipStrategy())               # Market-Lab ADX Trend Dip-Buy
        self.register(BullishEngulfingEMAStrategy())       # Market-Lab Bullish Engulfing @EMA
        self.register(HammerMAStrategy())                  # Market-Lab Hammer @MA
        self.register(GapAndGoStrategy())                  # Market-Lab Earnings-Style Gap & Go
        self.register(VCPTighteningBreakStrategy())        # Market-Lab VCP Tightening Breakout

        # Baseline Institutional Models
        self.register(TradeMovesORBStrategy())
        self.register(DarvasBoxStrategy())
        self.register(TrendPullbackStrategy())
        self.register(RSIOversoldBounceStrategy())
        self.register(WealthStar10EMAStrategy())
        self.register(SMCOrderBlockStrategy())
        self.register(RaschkeHolyGrailStrategy())
        self.register(TurtleSoupStrategy())
        self.register(WeinsteinStage2Strategy())
        self.register(QualityCompounderStrategy())
        self.register(CoffeeCanStrategy())

    def register(self, strategy: BaseStrategy):
        """Register a new strategy plugin."""
        self._strategies.append(strategy)

    def get_strategies(self) -> List[BaseStrategy]:
        """Returns the list of active strategies."""
        return list(self._strategies)

    def evaluate_all(self, bundle: Dict[str, Any]) -> List[StrategySignal]:
        """
        Evaluates the evidence bundle through every registered strategy independently.
        Returns the list of StrategySignal objects ready for the Risk Gate.
        """
        signals = []
        for strat in self._strategies:
            try:
                sig = strat.evaluate(bundle)
                signals.append(sig)
            except Exception as e:
                # Never let one strategy crash the entire pipeline
                pass
        return signals


# Global singleton registry instance
default_registry = StrategyRegistry()


def evaluate_quant_strategies_modular(bundle: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Backward-compatible helper returning dictionary signals."""
    signals = default_registry.evaluate_all(bundle)
    return [sig.to_dict() for sig in signals]

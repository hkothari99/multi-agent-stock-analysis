"""Strategies Package."""
from strategies.base import BaseStrategy, StrategySignal
from strategies.registry import StrategyRegistry, default_registry, evaluate_quant_strategies_modular

# 16 Core Strategies from System Architecture v4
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
from strategies.minervini_vcp import MinerviniVCPStrategy                    # Core 14
from strategies.hiren_vcp_10ema import HirenVCP10EMAStrategy                  # Core 15
from strategies.classical_setups import ClassicalSetupsStrategy                # Core 16
from strategies.bharat_trader_rs_zeroline import BharatTraderRSZeroLineStrategy # Core 17

# Baseline Institutional Models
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

__all__ = [
    "BaseStrategy",
    "StrategySignal",
    "StrategyRegistry",
    "default_registry",
    "evaluate_quant_strategies_modular",
    "CRSMomentumStrategy",
    "BullTrack3GreenLightsStrategy",
    "Bhanushali44SMAStrategy",
    "ThakkarTrendBreakoutStrategy",
    "TrendShort20EMAStrategy",
    "HimanshuMarketLeadersStrategy",
    "CrowdTrapMSSStrategy",
    "InsideBarFakeoutStrategy",
    "DeliveryTrend315Strategy",
    "WeeklySupportDryUpStrategy",
    "KISSHeikinAshi55Strategy",
    "TrendlinePullbackStrategy",
    "Donchian20ATRStrategy",
    "MinerviniVCPStrategy",
    "HirenVCP10EMAStrategy",
    "ClassicalSetupsStrategy",
    "BharatTraderRSZeroLineStrategy",
    "WeinsteinStage2Strategy",
    "RaschkeHolyGrailStrategy",
    "TurtleSoupStrategy",
    "AcademicORBStrategy",
    "SMCOrderBlockStrategy",
    "QualityCompounderStrategy",
    "TradeMovesORBStrategy",
    "DarvasBoxStrategy",
    "CoffeeCanStrategy",
    "TrendPullbackStrategy",
    "RSIOversoldBounceStrategy",
    "WealthStar10EMAStrategy",
]

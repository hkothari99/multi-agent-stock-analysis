"""
Abstract Strategy Interface & Common Signal Model.
Every quantitative trading strategy implements BaseStrategy to ensure
pluggability, modularity, and independent verification before passing to the Risk Gate.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from typing import Dict, Any, Optional


@dataclass
class StrategySignal:
    """Standardized institutional signal output produced by any strategy plugin."""
    name: str
    category: str
    horizon: str
    triggered: bool
    confidence: int  # 1 to 10 calibrated score
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    risk_reward: str
    setup_details: str
    execution_rules: str
    coded_exit_rules: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        """Convert signal to JSON-compatible dictionary."""
        return asdict(self)


class BaseStrategy(ABC):
    """Abstract Strategy Plugin Interface."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Name of the quantitative strategy."""
        pass

    @property
    @abstractmethod
    def category(self) -> str:
        """Category (e.g., Swing, Intraday, Mean-Reversion, Positional)."""
        pass

    @property
    @abstractmethod
    def horizon(self) -> str:
        """Holding horizon (e.g., 3-10 days, 0-1 day)."""
        pass

    @abstractmethod
    def evaluate(self, bundle: Dict[str, Any]) -> StrategySignal:
        """
        Evaluate market evidence bundle and produce a standardized StrategySignal.
        Must be deterministic, side-effect free, and strictly grounded in evidence.
        """
        pass

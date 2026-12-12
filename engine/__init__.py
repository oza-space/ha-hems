"""Solar and battery-aware device allocation domain logic."""

from .engine import SolAssistant
from .models import (
    AlgorithmConfig,
    DeviceOverride,
    DeviceProfile,
    SolarInput,
    SolarOutput,
)
from .prediction import ClearSkyPredictedOutput, PredictedOutput
from .strategies import (
    DebitStrategy,
    PIDControllerStrategy,
    WeightedDebitStrategy,
    create_debit_strategy,
)

__all__ = [
    "AlgorithmConfig",
    "DeviceOverride",
    "DeviceProfile",
    "ClearSkyPredictedOutput",
    "DebitStrategy",
    "PIDControllerStrategy",
    "PredictedOutput",
    "SolAssistant",
    "SolarInput",
    "SolarOutput",
    "WeightedDebitStrategy",
    "create_debit_strategy",
]

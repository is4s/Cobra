"""Cobra API extensions."""

from .plugins.fusion import (
    ExtendedFusionEngineType as ExtendedFusionEngineType,
    MarkedFusionEngine as MarkedFusionEngine,
)
from .plugins.fusion_strategy import (
    ExtendedFusionStrategyType as ExtendedFusionStrategyType,
    MarkedFusionStrategy as MarkedFusionStrategy,
    Marking as Marking,
    MarkingType as MarkingType,
)

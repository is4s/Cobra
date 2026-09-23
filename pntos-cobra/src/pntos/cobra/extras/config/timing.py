from dataclasses import dataclass, field
from enum import Enum

from pntos.cobra.config import (
    BaseConfig,
    ClockBiasStateBlockConfig,
    PreprocessorConfig,
    StateBlockConfig,
)


@dataclass(kw_only=True)
class TimingInputConfig(BaseConfig):
    group: str

    measurement_channel: str
    measurement_noise_sigma: float | None = None
    measurement_processor_label: str

    residual_monitoring_threshold: float | None = None

    input_offset_ns: int = 0

    coordinated: bool
    sb_config: StateBlockConfig


@dataclass
class TimingOrchestrationConfig(BaseConfig):
    group: str
    reference_clock: ClockBiasStateBlockConfig
    inputs: tuple[TimingInputConfig, ...]
    output_offset_ns: int = 0
    preprocessors: tuple[PreprocessorConfig, ...] | None = None


class FaultType(Enum):
    OUTAGE = 1
    JUMP = 2
    RAMP = 3


@dataclass
class FaultConfig(BaseConfig):
    group: str
    channel: str
    fault_type: FaultType
    start_time: float
    end_time: float
    fault_value: float | None


@dataclass(kw_only=True)
class FaultSimulatorPreprocessorConfig(PreprocessorConfig):
    group: str
    identifier: str = field(default='fault_simulator', init=False)
    channels: tuple[str, ...] | None
    regex: bool
    enabled: bool
    faults: tuple[FaultConfig, ...] | None


@dataclass(kw_only=True)
class TimeStandardPreprocessorConfig(PreprocessorConfig):
    group: str
    channels: tuple[str, ...] | None
    regex: bool
    identifier: str = field(default='time_standard', init=False)

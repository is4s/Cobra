from dataclasses import dataclass, field
from enum import Enum

from pntos.api import EstimateWithCovariance
from pntos.cobra.config import BaseConfig, PreprocessorConfig, StateBlockConfig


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


@dataclass(kw_only=True)
class ClockErrorStateBlockConfig(StateBlockConfig):
    """
    Configuration for the ClockErrorStateBlock, provided by StandardStateModelingPlugin.

    Attributes:
        group (str):
            Inherited from StateBlockConfig. The registry group in which to store this config.
        identifier (str):
            Inherited from StateBlockConfig. The identifier associated with the type of
            state block to use. This field is set to a constant value of `clock_error`,
            the identifier used to select the ClockErrorStateBlock in the
            StandardStateModelingPlugin.
        label (str):
            Inherited from StateBlockConfig. The unique label to associate with the instance of ClockErrorStateBlock added to the fusion engine.
        estimate_with_covariance (EstimateWithCovariance | None):
            Inherited from StateBlockConfig. The initial estimate and covariance of the clock bias states.
        aux_channels (tuple[str, ...] | None):
            Optional channels to map to this state block's `receive_aux_data` method.
            This field is set to a constant value of None, since the ClockErrorStateBlock
            does not require aux data.
        h_0 (float):
            White noise coefficient of allan deviation.
        h_neg2 (float):
            Random walk coefficient of allan deviation.
        q3 (float | None):
            Optional q3 value for the third state. If None, will use a 2-state model.

    """

    # INHERITED FIELDS
    group: str
    identifier: str = field(default='clock_error', init=False)
    label: str
    estimate_with_covariance: EstimateWithCovariance | None
    aux_channels: tuple[str, ...] | None = field(default=None, init=False)

    # UNIQUE FIELDS
    h_0: float
    h_neg2: float
    q3: float | None = None


@dataclass
class TimingOrchestrationConfig(BaseConfig):
    group: str
    reference_clock: ClockErrorStateBlockConfig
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

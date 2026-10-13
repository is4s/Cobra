from dataclasses import dataclass, field
from enum import Enum

from pntos.api import EstimateWithCovariance
from pntos.cobra.config import BaseConfig, PreprocessorConfig, StateBlockConfig


@dataclass(kw_only=True)
class TimingInputConfig(BaseConfig):
    """Config for a time measurement input.

    Attributes:

        group: Inherited from BaseConfig. Registry group in which to store this config.
        measurement_channel: Channel on which measurements will arrive.
        measurement_noise_sigma: Optional measurement noise standard deviation (seconds).
            If not provided, will use covariance on incoming time measurements.
        measurement_processor_label: Label to associate with time measurement processor created to process measurements on `measurement_channel`.
        residual_monitoring_threshold: Threshold over which to discard incoming measurements.
            Units are sigmas, such that measurements will be discarded if residual > threshold * sqrt(residual_covariance)
        input_offset_ns: Optional offset to apply to incoming measurements on `measurement_channel` to
            account for fixed cable or other hardware delays specific to that input.
        coordinated: True if incoming measurement is coordinated (GPS-disciplined), false if uncoordinated (free-running)
        sb_config: Config for state block estimating error in input clock (not to be confused with state block estimating error in reference clock).
            For coordinated clocks, this will be a 1-state FogmBlock a time-correlated bias.
            For uncoordinated, it will be a ClockErrorStateBlock like that used for the reference clock, estimating bias and drift of input clock.
    """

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
    """Config for MeasurementTime faults

    Attributes:

        group: Inherited from BaseConfig. Registry group in which to store this config.
        reference_clock: Configuration for state block estimating error in free-running reference clock.
        inputs: Configurations for one or more time measurement inputs.
        output_offset_ns: Optional offset to apply to output solution.
            This can be used to correct for fixed errors in the solution, due to cable or other hardware delays.
        preprocessors: Optional list of preprocessor configurations.
        publish_time_diff_msg: Whether to publish time difference message containing estimated
            error in reference clock in addition to the primary time message provided via request_solutions. Defaults to False.
    """

    group: str
    reference_clock: ClockErrorStateBlockConfig
    inputs: tuple[TimingInputConfig, ...]
    output_offset_ns: int = 0
    preprocessors: tuple[PreprocessorConfig, ...] | None = None
    publish_time_diff_msg: bool = False


class FaultType(Enum):
    OUTAGE = 1
    JUMP = 2
    RAMP = 3


@dataclass
class FaultConfig(BaseConfig):
    """Config for MeasurementTime faults

    Attributes:

        group: Inherited from BaseConfig. Registry group in which to store this config.
        channel: Channel on which to inject faults
        fault_type: Type of fault.
        start_time: Time (seconds) at which to begin the fault. This is relative to the first message received.
        end_time: Time (seconds) at which to end the fault. This is relative to the first message received.
        fault_value_attosec: For outages, this should be None. For jumps, this is an offset to apply to time measurements
            in attoseconds. For ramps, this is the slope of the ramp to apply in attoseconds/second.

    """

    group: str
    channel: str
    fault_type: FaultType
    start_time: float
    end_time: float
    fault_value_attosec: float | None


@dataclass(kw_only=True)
class FaultSimulatorPreprocessorConfig(PreprocessorConfig):
    group: str
    identifier: str = field(default='fault_simulator', init=False)
    channels: tuple[str, ...] | None
    regex: bool
    faults: tuple[FaultConfig, ...] | None


@dataclass(kw_only=True)
class TimeStandardPreprocessorConfig(PreprocessorConfig):
    group: str
    channels: tuple[str, ...] | None
    regex: bool
    identifier: str = field(default='time_standard', init=False)

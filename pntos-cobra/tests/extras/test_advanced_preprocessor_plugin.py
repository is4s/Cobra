from copy import deepcopy

import numpy as np
import pytest
from aspn23 import (
    MeasurementAltitude,
    MeasurementAltitudeErrorModel,
    MeasurementAltitudeReference,
    MeasurementTime,
    MeasurementTimeErrorModel,
    MeasurementVelocity,
    TypeHeader,
    TypeTimestamp,
)
from pntos.api import Message, RegistryPlugin
from pntos.cobra import StandardRegistryPlugin
from pntos.cobra.config import BaseConfig
from pntos.cobra.extras import AdvancedPreprocessorPlugin
from pntos.cobra.extras.config import (
    FaultConfig,
    FaultSimulatorPreprocessorConfig,
    FaultType,
    TimeStandardPreprocessorConfig,
    ZeroVelocity2dGeneratorConfig,
)
from pntos.cobra.extras.internal import (
    FaultSimPreprocessor,
    TimeStandardPreprocessor,
    ZeroVelocity2dGenerator,
)
from pntos.cobra.internal import StandardMediator

########## Config setup ###############
LATERAL_VEL_SIGMA = 0.5
VERTICAL_VEL_SIGMA = 1.0
zerovel2d_generator_config1 = ZeroVelocity2dGeneratorConfig(
    group='config/zerovel2d_generator_with_any_channel',
    lateral_vel_sigma=LATERAL_VEL_SIGMA,
    vertical_vel_sigma=VERTICAL_VEL_SIGMA,
    output_channel='/generated/zero/velocity2d',
)
zerovel2d_generator_config2 = ZeroVelocity2dGeneratorConfig(
    group='config/zerovel2d_generator_with_desired_channel',
    channels=('/sensor/foo',),
    lateral_vel_sigma=LATERAL_VEL_SIGMA,
    vertical_vel_sigma=VERTICAL_VEL_SIGMA,
    output_channel='/generated/zero/velocity2d',
)
zerovel2d_generator_config3 = ZeroVelocity2dGeneratorConfig(
    group='config/zerovel2d_generator_with_dt_trigger',
    channels=('/sensor/foo',),
    trigger_dt_sec=1.0,
    lateral_vel_sigma=LATERAL_VEL_SIGMA,
    vertical_vel_sigma=VERTICAL_VEL_SIGMA,
    output_channel='/generated/zero/velocity2d',
)

fault_simulator_config = FaultSimulatorPreprocessorConfig(
    group='config/fault_simulator',
    channels=('time',),
    regex=False,
    faults=(
        FaultConfig(
            group='config/outage',
            channel='time',
            fault_type=FaultType.OUTAGE,
            start_time=1.0,
            end_time=1.9,
            fault_value_attosec=None,
        ),
        FaultConfig(
            group='config/jump',
            channel='time',
            fault_type=FaultType.JUMP,
            start_time=2.0,
            end_time=2.9,
            fault_value_attosec=10_000_000_000.0,
        ),
        FaultConfig(
            group='config/ramp',
            channel='time',
            fault_type=FaultType.RAMP,
            start_time=3.0,
            end_time=4.9,
            fault_value_attosec=10_000_000_000.0,
        ),
    ),
)
time_standard_preprocessor_config = TimeStandardPreprocessorConfig(
    group='config/time_standard',
    channels=('time',),
    regex=False,
)
config_list: list[BaseConfig] = [
    zerovel2d_generator_config1,
    zerovel2d_generator_config2,
    zerovel2d_generator_config3,
    fault_simulator_config,
    time_standard_preprocessor_config,
]


########## Utility functions ###############
def create_aspn_altitude(identifier: str) -> Message:
    header = TypeHeader(0, 0, 0, 0)
    time = TypeTimestamp(0)
    alt = MeasurementAltitude(
        header,
        time,
        MeasurementAltitudeReference.HAE,
        200.0,
        0.2,
        MeasurementAltitudeErrorModel.NONE,
        error_model_params=np.array([]),
        integrity=[],
    )

    return Message(alt, identifier)


def create_time_message(
    time_of_validity_ns: int,
    measurement_time_ns: int,
    clock_id: int = 1,
) -> Message:
    measurement = MeasurementTime(
        TypeHeader(0, 0, 0, 0),
        TypeTimestamp(time_of_validity_ns),
        0,
        np.array([clock_id]),
        np.array([measurement_time_ns]),
        np.array([0]),
        9,
        np.array([[0.5]]),
        MeasurementTimeErrorModel.NONE,
        np.array([]),
        [],
    )
    return Message(measurement, 'time')


########## Preprocessor Plugin Tests ###############


@pytest.fixture
def mediator() -> StandardMediator:
    registry_plugin = StandardRegistryPlugin('Standard registry', config=config_list)
    mediator = StandardMediator(registry_plugin.identifier, RegistryPlugin)
    registry_plugin.init_plugin(mediator=mediator)
    registry = registry_plugin.new_registry()
    StandardMediator.registry = registry
    return mediator


@pytest.fixture
def preprocessor_plugin(
    mediator: StandardMediator,
) -> AdvancedPreprocessorPlugin:
    ds_plugin = AdvancedPreprocessorPlugin('preprocessor_plugin')
    ds_plugin.init_plugin(mediator=mediator)
    return ds_plugin


def test_plugin_constructor(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> None:
    assert preprocessor_plugin.identifier == 'preprocessor_plugin'
    assert len(preprocessor_plugin.preprocessor_identifiers) == 3


def test_invalid_mediator() -> None:
    ds_plugin = AdvancedPreprocessorPlugin('preprocessor_plugin')
    ds_plugin.init_plugin()
    assert not ds_plugin.new_preprocessor(0, 'test')


def test_invalid_index(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> None:
    assert preprocessor_plugin.new_preprocessor(-1, 'test') is None
    assert (
        preprocessor_plugin.new_preprocessor(
            len(preprocessor_plugin.preprocessor_identifiers), 'test'
        )
        is None
    )


################## Shared Preprocessor Tests #################


@pytest.mark.parametrize(
    'preprocessor_id',
    ['zero_velocity2d_generator', 'fault_simulator'],
)
def test_bad_config_group(
    preprocessor_plugin: AdvancedPreprocessorPlugin, preprocessor_id: str
) -> None:
    idx = preprocessor_plugin.preprocessor_identifiers.index(preprocessor_id)
    preprocessor = preprocessor_plugin.new_preprocessor(idx, 'wrong_group')
    assert preprocessor is None


@pytest.mark.parametrize(
    'preprocessor_id',
    argvalues=['zero_velocity2d_generator', 'fault_simulator'],
)
def test_no_config_group(
    preprocessor_plugin: AdvancedPreprocessorPlugin, preprocessor_id: str
) -> None:
    idx = preprocessor_plugin.preprocessor_identifiers.index(preprocessor_id)
    preprocessor = preprocessor_plugin.new_preprocessor(idx, None)
    assert preprocessor is None


########### ZeroVelocity2dGenerator Preprocessor Tests ##############


def _contains_zerovel2d_message(messages: list[Message]) -> bool:
    """Check that messages array contains a generated zerovel2d message"""

    if len(messages) != 2:
        return False

    alt = messages[0].wrapped_message
    if not isinstance(alt, MeasurementAltitude):
        return False

    zerovel2d = messages[1].wrapped_message
    if not isinstance(zerovel2d, MeasurementVelocity):
        return False

    if zerovel2d.x is not None or zerovel2d.y != 0.0 or zerovel2d.z != 0.0:
        return False

    expected_cov = np.diag(np.square([LATERAL_VEL_SIGMA, VERTICAL_VEL_SIGMA]))
    return bool(np.all(zerovel2d.covariance == expected_cov))


@pytest.fixture
def zero_velocity2d_generator1(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> ZeroVelocity2dGenerator:
    idx = preprocessor_plugin.preprocessor_identifiers.index(
        ZeroVelocity2dGeneratorConfig.identifier
    )
    preprocessor = preprocessor_plugin.new_preprocessor(
        idx, zerovel2d_generator_config1.group
    )
    assert preprocessor is not None
    assert isinstance(preprocessor, ZeroVelocity2dGenerator)
    return preprocessor


@pytest.fixture
def zero_velocity2d_generator2(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> ZeroVelocity2dGenerator:
    idx = preprocessor_plugin.preprocessor_identifiers.index(
        ZeroVelocity2dGeneratorConfig.identifier
    )
    preprocessor = preprocessor_plugin.new_preprocessor(
        idx, zerovel2d_generator_config2.group
    )
    assert preprocessor is not None
    assert isinstance(preprocessor, ZeroVelocity2dGenerator)
    return preprocessor


@pytest.fixture
def zero_velocity2d_generator3(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> ZeroVelocity2dGenerator:
    idx = preprocessor_plugin.preprocessor_identifiers.index(
        ZeroVelocity2dGeneratorConfig.identifier
    )
    preprocessor = preprocessor_plugin.new_preprocessor(
        idx, zerovel2d_generator_config3.group
    )
    assert preprocessor is not None
    assert isinstance(preprocessor, ZeroVelocity2dGenerator)
    return preprocessor


def test_generator_with_any_channel(
    zero_velocity2d_generator1: ZeroVelocity2dGenerator,
) -> None:
    assert zerovel2d_generator_config1.channels is None

    # zerovel2d message generated from any channel
    msg = create_aspn_altitude('foo')
    out_msgs = zero_velocity2d_generator1.process_pntos_message(msg)
    assert _contains_zerovel2d_message(out_msgs)

    msg.source_identifier = 'bar'
    out_msgs = zero_velocity2d_generator1.process_pntos_message(msg)
    assert _contains_zerovel2d_message(out_msgs)


def test_generator_with_desired_channel(
    zero_velocity2d_generator2: ZeroVelocity2dGenerator,
) -> None:
    assert zerovel2d_generator_config2.channels is not None

    # no message generated from undesired channel
    msg = create_aspn_altitude('irrelevant' + zerovel2d_generator_config2.channels[0])
    out_msgs = zero_velocity2d_generator2.process_pntos_message(msg)
    assert not _contains_zerovel2d_message(out_msgs)

    # zerovel2d message generated from desired channel
    msg.source_identifier = zerovel2d_generator_config2.channels[0]
    out_msgs = zero_velocity2d_generator2.process_pntos_message(msg)
    assert _contains_zerovel2d_message(out_msgs)


def test_generator_with_dt_trigger(
    zero_velocity2d_generator3: ZeroVelocity2dGenerator,
) -> None:
    # no message generated from undesired channel
    assert zerovel2d_generator_config3.channels is not None
    msg = create_aspn_altitude('irrelevant' + zerovel2d_generator_config3.channels[0])
    assert isinstance(msg.wrapped_message, MeasurementAltitude)
    out_msgs = zero_velocity2d_generator3.process_pntos_message(msg)
    assert not _contains_zerovel2d_message(out_msgs)

    # zerovel2d message generated from first message received on desired channel
    msg.source_identifier = zerovel2d_generator_config3.channels[0]
    out_msgs = zero_velocity2d_generator3.process_pntos_message(msg)
    assert _contains_zerovel2d_message(out_msgs)

    # no message generated after 0.5 * trigger_dt has elapsed since last message
    trigger_dt = zerovel2d_generator_config3.trigger_dt_sec
    assert trigger_dt is not None
    trigger_dt_ns = int(trigger_dt * 1e9)
    msg.wrapped_message.time_of_validity.elapsed_nsec += trigger_dt_ns // 2
    out_msgs = zero_velocity2d_generator3.process_pntos_message(msg)
    assert not _contains_zerovel2d_message(out_msgs)

    # zerovel2d message generated after an additional 0.5 * trigger_dt has elapsed
    msg.wrapped_message.time_of_validity.elapsed_nsec += trigger_dt_ns // 2
    out_msgs = zero_velocity2d_generator3.process_pntos_message(msg)
    assert _contains_zerovel2d_message(out_msgs)


############### Fault sim preprocessor tests #################


@pytest.fixture
def fault_sim_preprocessor(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> FaultSimPreprocessor:
    preprocessor_index = preprocessor_plugin.preprocessor_identifiers.index(
        FaultSimulatorPreprocessorConfig.identifier
    )
    preprocessor = preprocessor_plugin.new_preprocessor(
        preprocessor_index, 'config/fault_simulator'
    )
    assert isinstance(preprocessor, FaultSimPreprocessor)
    return preprocessor


def test_fault_sim_preprocessor(
    fault_sim_preprocessor: FaultSimPreprocessor,
) -> None:
    msg = create_time_message(0, 0)
    assert isinstance(msg.wrapped_message, MeasurementTime)

    # The first message used as t0 for relative time calculation, is not modified.
    # Deepcopy before passing in to ensure that we aren't just comparing output message to itself
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec == msg.wrapped_message.elapsed_nsec

    # Message discarded during outage
    msg.wrapped_message.time_of_validity.elapsed_nsec = 1_000_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is None

    # Fixed offset applied during jump
    msg.wrapped_message.time_of_validity.elapsed_nsec = 2_000_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec - msg.wrapped_message.elapsed_nsec == 10

    ### Growing offset applied during ramp
    # No offset at start of ramp
    msg.wrapped_message.time_of_validity.elapsed_nsec = 3_000_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec == msg.wrapped_message.elapsed_nsec

    # 5 ns offset in middle of ramp
    msg.wrapped_message.time_of_validity.elapsed_nsec = 3_500_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec - msg.wrapped_message.elapsed_nsec == 5

    # 10 ns offset at end of ramp
    msg.wrapped_message.time_of_validity.elapsed_nsec = 4_000_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec - msg.wrapped_message.elapsed_nsec == 10

    # No offset after faults are done
    msg.wrapped_message.time_of_validity.elapsed_nsec = 5_000_000_000
    out = fault_sim_preprocessor.process_pntos_message(deepcopy(msg))
    assert out is not None
    assert isinstance(out[0].wrapped_message, MeasurementTime)
    assert out[0].wrapped_message.elapsed_nsec == msg.wrapped_message.elapsed_nsec


############### Time standard preprocessor tests #################


@pytest.fixture
def time_standard_preprocessor(
    preprocessor_plugin: AdvancedPreprocessorPlugin,
) -> TimeStandardPreprocessor:
    preprocessor_index = preprocessor_plugin.preprocessor_identifiers.index(
        TimeStandardPreprocessorConfig.identifier
    )
    preprocessor = preprocessor_plugin.new_preprocessor(preprocessor_index)
    assert isinstance(preprocessor, TimeStandardPreprocessor)
    return preprocessor


@pytest.mark.parametrize(
    ('clock_id', 'offset_ns', 'expected_clock_id'),
    [
        (0, 0, 0),  # ASPN system time cannot be converted
        (1, 0, 1),  # TAI is unmodified
        (2, 37_000_000_000, 1),  # UTC
        (3, 315_964_809_000_000_000, 1),  # GPS
        (4, 935_280_009_000_000_000, 1),  # Galileo
        (5, 315_964_837_000_000_000, 1),  # GLONASS
        (6, 1_136_073_623_000_000_000, 1),  # BeiDou
        (7, 0, 7),  # Unknown time standard cannot be converted
    ],
)
def test_time_standard_preprocessor(
    time_standard_preprocessor: TimeStandardPreprocessor,
    clock_id: int,
    offset_ns: int,
    expected_clock_id: int,
) -> None:
    original_tov_ns = 0
    original_time_ns = 0
    message = create_time_message(original_tov_ns, original_time_ns, clock_id=clock_id)

    assert time_standard_preprocessor.process_pntos_message(message) == [message]

    measurement = message.wrapped_message
    assert isinstance(measurement, MeasurementTime)
    assert measurement.time_of_validity.elapsed_nsec == original_tov_ns
    assert measurement.elapsed_nsec[0] == original_time_ns + offset_ns
    assert measurement.clock_id[0] == expected_clock_id

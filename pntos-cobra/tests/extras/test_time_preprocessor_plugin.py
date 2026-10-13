from copy import deepcopy

import numpy as np
import pytest
from aspn23 import (
    MeasurementTime,
    MeasurementTimeErrorModel,
    TypeHeader,
    TypeTimestamp,
)
from pntos.api import Message, RegistryPlugin
from pntos.cobra import StandardRegistryPlugin
from pntos.cobra.config import BaseConfig
from pntos.cobra.extras import TimePreprocessorPlugin
from pntos.cobra.extras.config import (
    FaultConfig,
    FaultSimulatorPreprocessorConfig,
    FaultType,
    TimeStandardPreprocessorConfig,
)
from pntos.cobra.extras.internal import FaultSimPreprocessor, TimeStandardPreprocessor
from pntos.cobra.internal import StandardMediator

config: list[BaseConfig] = [
    FaultSimulatorPreprocessorConfig(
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
    ),
    TimeStandardPreprocessorConfig(
        group='config/time_standard',
        channels=('time',),
        regex=False,
    ),
]


@pytest.fixture
def mediator() -> StandardMediator:
    registry_plugin = StandardRegistryPlugin('Standard registry', config=config)
    configured_mediator = StandardMediator(registry_plugin.identifier, RegistryPlugin)
    registry_plugin.init_plugin(mediator=configured_mediator)
    StandardMediator.registry = registry_plugin.new_registry()
    StandardMediator._controller_plugin = None
    return configured_mediator


@pytest.fixture
def time_preprocessor_plugin(mediator: StandardMediator) -> TimePreprocessorPlugin:
    plugin = TimePreprocessorPlugin('time_preprocessor_plugin')
    plugin.init_plugin(mediator=mediator)
    assert len(plugin.preprocessor_identifiers) == 2
    return plugin


@pytest.fixture
def fault_sim_preprocessor(
    time_preprocessor_plugin: TimePreprocessorPlugin,
) -> FaultSimPreprocessor:
    preprocessor_index = time_preprocessor_plugin.preprocessor_identifiers.index(
        FaultSimulatorPreprocessorConfig.identifier
    )
    preprocessor = time_preprocessor_plugin.new_preprocessor(
        preprocessor_index, 'config/fault_simulator'
    )
    assert isinstance(preprocessor, FaultSimPreprocessor)
    return preprocessor


@pytest.fixture
def time_standard_preprocessor(
    time_preprocessor_plugin: TimePreprocessorPlugin,
) -> TimeStandardPreprocessor:
    preprocessor_index = time_preprocessor_plugin.preprocessor_identifiers.index(
        TimeStandardPreprocessorConfig.identifier
    )
    preprocessor = time_preprocessor_plugin.new_preprocessor(preprocessor_index)
    assert isinstance(preprocessor, TimeStandardPreprocessor)
    return preprocessor


def time_message(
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


@pytest.mark.parametrize(('processor_index'), (-1, 2))
def test_invalid_index(
    time_preprocessor_plugin: TimePreprocessorPlugin, processor_index: int
) -> None:
    assert time_preprocessor_plugin.new_preprocessor(processor_index, 'config') is None


############### Fault sim preprocessor tests #################


def test_no_config_group(time_preprocessor_plugin: TimePreprocessorPlugin) -> None:
    with pytest.raises(AssertionError):
        time_preprocessor_plugin.new_preprocessor(0)


def test_fault_sim_preprocessor(
    fault_sim_preprocessor: FaultSimPreprocessor,
) -> None:
    msg = time_message(0, 0)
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
    message = time_message(original_tov_ns, original_time_ns, clock_id=clock_id)

    assert time_standard_preprocessor.process_pntos_message(message) == [message]

    measurement = message.wrapped_message
    assert isinstance(measurement, MeasurementTime)
    assert measurement.time_of_validity.elapsed_nsec == original_tov_ns
    assert measurement.elapsed_nsec[0] == original_time_ns + offset_ns
    assert measurement.clock_id[0] == expected_clock_id

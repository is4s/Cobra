from unittest.mock import MagicMock

import numpy as np
import pytest
from aspn23 import (
    MeasurementTime,
    MeasurementTimeErrorModel,
    TypeHeader,
    TypeTimestamp,
)
from pntos.api import (
    EstimateWithCovariance,
    EstimateWithCovarianceType,
    Message,
    RegistryPlugin,
    StandardFusionEngine,
    StandardMeasurementProcessor,
    StandardStateBlock,
    StandardStateModelProvider,
)
from pntos.cobra import StandardRegistryPlugin
from pntos.cobra.config import BaseConfig
from pntos.cobra.extras import AdvancedStateModelingPlugin
from pntos.cobra.extras.config import ClockErrorStateBlockConfig, TimingInputConfig
from pntos.cobra.extras.internal import ClockErrorStateBlock, TimeMeasurementProcessor
from pntos.cobra.internal import StandardMediator

test_config: list[BaseConfig] = [
    TimingInputConfig(
        group='config/time_input',
        measurement_channel='time',
        measurement_noise_sigma=0.25,
        measurement_processor_label='time_processor',
        residual_monitoring_threshold=3.0,
        input_offset_ns=15,
        coordinated=True,
        sb_config=ClockErrorStateBlockConfig(
            group='config/clock_error',
            label='clock_error',
            estimate_with_covariance=EstimateWithCovariance(
                EstimateWithCovarianceType.EWC_GENERIC,
                estimate=np.zeros(3),
                covariance=np.eye(3),
            ),
            h_0=2e-20,
            h_neg2=4e-29,
        ),
    ),
]


@pytest.fixture
def mediator() -> StandardMediator:
    registry_plugin = StandardRegistryPlugin('Standard registry', config=test_config)
    mediator = StandardMediator(registry_plugin.identifier, RegistryPlugin)
    registry_plugin.init_plugin(mediator=mediator)
    StandardMediator.registry = registry_plugin.new_registry()
    StandardMediator._controller_plugin = None
    return mediator


@pytest.fixture
def state_modeling_plugin(mediator: StandardMediator) -> AdvancedStateModelingPlugin:
    plugin = AdvancedStateModelingPlugin('clock_state_modeling')
    plugin.init_plugin(mediator=mediator)
    return plugin


@pytest.fixture
def state_model_provider(
    state_modeling_plugin: AdvancedStateModelingPlugin,
) -> StandardStateModelProvider:
    provider = state_modeling_plugin.new_state_model_provider(
        StandardStateModelProvider
    )
    assert isinstance(provider, StandardStateModelProvider)
    return provider


@pytest.fixture
def clock_error_block(
    state_model_provider: StandardStateModelProvider, mediator: StandardMediator
) -> StandardStateBlock:
    block = state_model_provider.new_block(0, None, 'clock_error', 'config/clock_error')
    assert block is not None
    assert isinstance(block, ClockErrorStateBlock)
    assert block.num_states == 2

    return block


@pytest.fixture
def time_processor(
    state_model_provider: StandardStateModelProvider,
    mediator: StandardMediator,
) -> TimeMeasurementProcessor:
    processor = state_model_provider.new_processor(
        0,
        MagicMock(spec=StandardFusionEngine),
        'time_processor',
        ['clock_error'],
        'config/time_input',
    )

    assert isinstance(processor, StandardMeasurementProcessor)
    assert isinstance(processor, TimeMeasurementProcessor)
    assert processor.label == 'time_processor'
    assert processor.state_block_labels == ['clock_error']
    assert processor.measurement_noise_sigma == 0.25
    assert processor.constant_input_bias == 15
    assert processor.residual_monitoring_threshold == 3.0
    assert processor.coordinated is True
    assert processor.mediator is mediator
    return processor


def time_message(
    tov_ns: int,
    disciplined_offset_ns: int,
) -> Message:
    measurement = MeasurementTime(
        TypeHeader(0, 0, 0, 0),
        TypeTimestamp(tov_ns),
        0,
        np.array([1]),
        np.array([tov_ns + disciplined_offset_ns]),
        np.array([0]),
        9,
        np.array([[0.5]]),
        MeasurementTimeErrorModel.NONE,
        np.array([]),
        [],
    )
    return Message(measurement, 'time')


def test_unsupported_fusion_type(
    state_modeling_plugin: AdvancedStateModelingPlugin,
) -> None:
    invalid_sm_provider = state_modeling_plugin.new_state_model_provider(
        EstimateWithCovarianceType
    )
    assert invalid_sm_provider is None


def test_provider_identifiers(state_model_provider: StandardStateModelProvider) -> None:
    assert state_model_provider.processor_identifiers is not None
    assert len(state_model_provider.processor_identifiers) == 1
    assert state_model_provider.block_identifiers is not None
    assert len(state_model_provider.block_identifiers) == 1
    assert state_model_provider.virtual_block_identifiers is None


@pytest.mark.parametrize(
    ('block_index', 'config_group'),
    [(1, 'config/clock_error'), (0, None), (0, 'config/missing')],
)
def test_invalid_clock_block_configuration(
    state_model_provider: StandardStateModelProvider,
    block_index: int,
    config_group: str | None,
) -> None:
    block = state_model_provider.new_block(
        block_index, None, 'clock_error', config_group
    )
    assert block is None


@pytest.mark.parametrize(
    ('processor_index', 'config_group'),
    [(0, 'config/time_input'), (0, None), (0, 'config/missing')],
)
def test_invalid_time_processor_configuration(
    state_model_provider: StandardStateModelProvider,
    processor_index: int,
    config_group: str | None,
) -> None:
    processor = state_model_provider.new_processor(
        processor_index, None, 'time', ['clock'], config_group
    )
    assert processor is None


def test_generate_dynamics_2state(clock_error_block: ClockErrorStateBlock) -> None:
    t_start = TypeTimestamp(376_000_000)
    t_stop = TypeTimestamp(1_242_300_000)
    dt = (t_stop.elapsed_nsec - t_start.elapsed_nsec) * 1e-9
    dt2 = dt * dt
    pi_sq = np.pi * np.pi
    h0 = clock_error_block._h_0
    hneg2 = clock_error_block._h_neg2
    index_one = 0.5 * h0 * dt + (2.0 / 3) * pi_sq * hneg2 * dt * dt2
    diagonal = pi_sq * hneg2 * dt2
    index_four = 2 * pi_sq * hneg2 * dt

    expected_Phi = np.array([[1, dt], [0, 1]])
    expected_Qd = np.array([[index_one, diagonal], [diagonal, index_four]])

    dyn = clock_error_block.generate_dynamics(None, t_start, t_stop)  # ty:ignore[invalid-argument-type]

    init_x = np.array([0.0, 1.0])
    prop_x = dyn.g(init_x)
    assert np.allclose(prop_x, init_x + np.array([1.0 * dt, 0.0]))

    assert np.allclose(expected_Phi, dyn.Phi, 1e-25, 0.0)
    assert np.allclose(expected_Qd, dyn.Qd, 1e-25, 0.0)


def test_generate_dynamics_3state(clock_error_block: ClockErrorStateBlock) -> None:
    clock_error_block.num_states = 3
    clock_error_block._q3 = 0.0

    t_start = TypeTimestamp(376_000_000)
    t_stop = TypeTimestamp(1_242_300_000)
    dt = (t_stop.elapsed_nsec - t_start.elapsed_nsec) * 1e-9
    dt2 = dt * dt
    pi_sq = np.pi * np.pi
    h0 = clock_error_block._h_0
    hneg2 = clock_error_block._h_neg2
    q3 = clock_error_block._q3
    ct = pi_sq * hneg2 * dt2
    third_state = np.array(
        [
            [
                (1.0 / 20) * q3 * dt2 * dt2 * dt,
                (1.0 / 8) * q3 * dt2 * dt2,
                (1.0 / 6) * q3 * dt2 * dt,
            ],
            [
                (1.0 / 8) * q3 * dt2 * dt2,
                (1.0 / 3) * q3 * dt * dt2,
                (1.0 / 2) * q3 * dt2,
            ],
            [
                (1.0 / 6) * q3 * dt2 * dt,
                (1.0 / 2) * q3 * dt2,
                q3 * dt,
            ],
        ]
    )

    expected_Phi = np.array(
        [
            [1.0, dt, 0.5 * dt2],
            [0, 1.0, dt],
            [0, 0, 1.0],
        ]
    )
    expected_Qd = (
        np.array(
            [
                [0.5 * h0 * dt + (2.0 / 3) * pi_sq * hneg2 * dt * dt2, ct, 0],
                [ct, 2 * pi_sq * hneg2 * dt, 0],
                [0, 0, 0],
            ]
        )
        + third_state
    )

    dyn = clock_error_block.generate_dynamics(None, t_start, t_stop)  # ty:ignore[invalid-argument-type]

    init_x = np.array([0.0, 1.0, 0.1])
    prop_x = dyn.g(init_x)
    assert np.allclose(
        prop_x, init_x + np.array([1.0 * dt + 0.1 * 0.5 * dt2, 0.1 * dt, 0.0])
    )

    assert np.allclose(expected_Phi, dyn.Phi, 1e-25, 0.0)
    assert np.allclose(expected_Qd, dyn.Qd, 1e-25, 0.0)


def gen_x_and_p(block_labels: list[str]) -> EstimateWithCovariance:
    assert block_labels == ['clock_error']
    return EstimateWithCovariance(
        EstimateWithCovarianceType.EWC_GENERIC,
        estimate=np.zeros((2, 1)),
        covariance=np.eye(2),
    )


def test_bad_measurement(
    time_processor: TimeMeasurementProcessor,
) -> None:
    model = time_processor.generate_model(
        Message(TypeTimestamp(0), 'not_time'), gen_x_and_p
    )
    assert model is None


def test_time_processor_generate_model(
    mediator: StandardMediator,
    time_processor: TimeMeasurementProcessor,
) -> None:
    first_model = time_processor.generate_model(
        time_message(tov_ns=1_000_000_000, disciplined_offset_ns=115),
        gen_x_and_p,
    )
    assert first_model is not None
    assert np.allclose(first_model.z, [[0.0]])

    model = time_processor.generate_model(
        time_message(tov_ns=2_000_000_000, disciplined_offset_ns=120),
        gen_x_and_p,
    )

    assert model is not None
    state = gen_x_and_p(time_processor.state_block_labels)
    assert np.allclose(model.z, [[5e-9]])
    assert np.array_equal(model.H, [[1.0, 0.0]])
    assert np.array_equal(model.h(state.estimate), model.H @ state.estimate)
    assert np.array_equal(model.R, [[0.25**2]])
    assert time_processor.init_ref_bias == 100

    with mediator.registry.batch_start('timing_filter') as timing_values:
        assert timing_values['init_bias_nsec'] == 100

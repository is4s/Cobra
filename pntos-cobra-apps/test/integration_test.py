#!/usr/bin/env python3

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from navanalysis.lcm.data import PvaData, TimeData
from navanalysis.lcm.error import calc_tilts
from navanalysis.lcm.interpolation import interpolate_array, interpolate_pva
from navanalysis.lcm.log_readers import read_pva, read_time
from numpy.typing import NDArray
from pntos.api import LoggingLevel
from pntos.cobra.utils import (
    run_pntos_with_log_transport,
    run_pntos_with_network_transport,
    run_pntos_with_ros_transport,
)
from pntos.cobra.utils.apps import kill, run_app
from pntos_cobra_datasets_lcm import EXAMPLE_LCM_LOG
from pntos_cobra_datasets_ros import EXAMPLE_ROS_LOG

OUTPUT_LOG = Path('pntos_output.log')
OUTPUT_BAG = OUTPUT_LOG.parent / OUTPUT_LOG.stem
SOLUTION_CHANNEL = '/solution/pntos/pva'
TRUTH_CHANNEL = '/sensor/ins-d/pva'

# Use non-GUI backend for any plots that apps generate, since we just want to
# programmatically validate the filter solution
os.environ['MPLBACKEND'] = 'Agg'


@dataclass
class ErrorLimits:
    std_thresh: float
    max_thresh: float
    pct_below_1sigma: float = 68.0
    pct_below_2sigma: float = 95.0
    pct_below_3sigma: float = 99.0


def validate_error(
    error: NDArray[np.float64], sigma: NDArray[np.float64], limits: ErrorLimits
) -> None:
    abs_error = np.abs(error)
    pct_below_1sigma = np.mean(abs_error <= sigma, axis=0) * 100
    pct_below_2sigma = np.mean(abs_error <= sigma * 2, axis=0) * 100
    pct_below_3sigma = np.mean(abs_error <= sigma * 3, axis=0) * 100
    std_err = np.abs(np.std(error, axis=0))
    max_err = np.max(abs_error, axis=0)

    # ensure specific percentage of error below 1-sigma, 2-sigma, and 3-sigma
    assert np.all(pct_below_1sigma >= limits.pct_below_1sigma)
    assert np.all(pct_below_2sigma >= limits.pct_below_2sigma)
    assert np.all(pct_below_3sigma >= limits.pct_below_3sigma)

    # ensure error is below expected standard deviation and max err limits
    assert np.all(std_err < limits.std_thresh)
    assert np.all(max_err < limits.max_thresh)


def validate_results(
    pva: PvaData,
    truth: PvaData,
    num_points: float,
    pos_err_limits: ErrorLimits,
    vel_err_limits: ErrorLimits,
    tilt_err_limits: ErrorLimits,
    expected_start_time_offset: float = 0.0,
) -> None:
    assert not isinstance(pva.time, list)
    assert not isinstance(truth.time, list)
    assert not isinstance(pva.vel, list)
    assert not isinstance(pva.ned_sig, list)
    assert not isinstance(pva.vel_sig, list)
    assert not isinstance(pva.tilt_sig, list)

    filter_time = pva.time
    truth_time = truth.time

    # ensure solution has enough points
    assert filter_time.size == num_points

    # ensure solution has no NANs
    assert not np.isnan(pva.ned).any()
    assert not np.isnan(pva.vel).any()
    assert not np.isnan(pva.rpy).any()
    assert not np.isnan(pva.ned_sig).any()
    assert not np.isnan(pva.vel_sig).any()
    assert not np.isnan(pva.tilt_sig).any()

    # ensure solution starts and ends within 3 seconds of truth start and end
    assert abs(filter_time[0] - expected_start_time_offset - truth_time[0]) < 3.0  # noqa: PLR2004
    assert abs(filter_time[-1] - truth_time[-1]) < 3  # noqa: PLR2004

    # Interpolate truth onto solution times so that we can calculate the solution error
    interp_truth_pva = interpolate_pva(pva.time, truth)
    ned_err = pva.ned - interp_truth_pva.ned
    vel_err = pva.vel - interp_truth_pva.vel
    rpy_rad = np.deg2rad(pva.rpy)
    truth_rpy_rad = np.deg2rad(interp_truth_pva.rpy)
    tilt_err = np.rad2deg(calc_tilts(truth_rpy_rad, rpy_rad))

    # ensure PVA errors are within expected limits
    validate_error(ned_err, pva.ned_sig, limits=pos_err_limits)
    validate_error(vel_err, pva.vel_sig, limits=vel_err_limits)
    validate_error(tilt_err, pva.tilt_sig, limits=tilt_err_limits)


def validate_time_results(
    filter: TimeData,
    truth: TimeData,
    num_points: float,
    time_err_limits: ErrorLimits,
    expected_start_time_offset: float = 0.0,
) -> None:
    LEAP_SECOND_OFFSET_S = 37
    assert not isinstance(filter.time, list)
    assert not isinstance(filter.meas_ns, list)
    assert not isinstance(filter.sigma, list)
    assert not isinstance(truth.time, list)
    assert not isinstance(truth.meas_ns, list)

    # ensure solution has enough points
    assert filter.time.size == num_points

    # ensure solution has no NANs
    assert not np.isnan(filter.meas_ns).any()
    assert not np.isnan(filter.sigma).any()

    # ensure solution starts and ends within 3 seconds of truth start and end
    assert abs(filter.time[0] - expected_start_time_offset - truth.time[0]) < 3.0  # noqa: PLR2004
    assert abs(filter.time[-1] - truth.time[-1]) < 3  # noqa: PLR2004

    # Interpolate truth onto solution times so that we can calculate the solution error
    meas_t0 = truth.meas_ns[0]
    truth_meas_time_s = (truth.meas_ns - meas_t0) * 1e-9
    filter_meas_time_s = (filter.meas_ns - meas_t0) * 1e-9
    truth_meas_time_s = interpolate_array(truth.time, truth_meas_time_s, filter.time)
    time_err_s = filter_meas_time_s - truth_meas_time_s - LEAP_SECOND_OFFSET_S
    time_err_ns = time_err_s * 1e9

    # ensure PVA errors are within expected limits
    validate_error(time_err_ns, filter.sigma * 1e9, limits=time_err_limits)


def test_dummy_app() -> None:
    app_process = None
    try:
        # Doesn't do anything fancy, just make sure it runs.
        app_process = run_app(
            Path('pntos-cobra-apps/src/pntos/apps/dummy/minimal.py'),
            args=None,
            validate=LoggingLevel.WARN,
        )
    finally:
        if app_process is not None:  # ty: ignore[redundant-condition-strict]
            kill(app_process)


def test_tutorial_pos_ins_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/tutorial/pos_ins.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2593,
        pos_err_limits=ErrorLimits(std_thresh=2.0, max_thresh=4.0, pct_below_1sigma=60),
        vel_err_limits=ErrorLimits(std_thresh=0.11, max_thresh=1.0),
        tilt_err_limits=ErrorLimits(
            std_thresh=0.85, max_thresh=3.6, pct_below_1sigma=48, pct_below_2sigma=91
        ),
    )


def test_standard_pos_ins_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_ins.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.6),
        expected_start_time_offset=10.0,
    )


def test_standard_pos_ins_record_states_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_ins_record_states.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.6),
        expected_start_time_offset=10.0,
    )


def test_standard_pos_ins_network_app() -> None:
    run_pntos_with_network_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/lcm_relay.py'),
        Path(EXAMPLE_LCM_LOG),
        output_log=OUTPUT_LOG,
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2584,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.6),
        expected_start_time_offset=10.0,
    )


def test_tutorial_pos_ins_vel_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/tutorial/pos_vel_ins.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2593,
        # TODO: these limits are very high
        pos_err_limits=ErrorLimits(
            std_thresh=2.0,
            max_thresh=4.5,
            pct_below_1sigma=40,
            pct_below_2sigma=70,
            pct_below_3sigma=95,
        ),
        vel_err_limits=ErrorLimits(
            std_thresh=0.2,
            max_thresh=1.5,
            pct_below_1sigma=55,
            pct_below_2sigma=75,
            pct_below_3sigma=85,
        ),
        tilt_err_limits=ErrorLimits(
            std_thresh=2.0,
            max_thresh=6.0,
            pct_below_1sigma=20,
            pct_below_2sigma=50,
            pct_below_3sigma=60,
        ),
    )


def test_standard_pos_ins_leverarm_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_ins_leverarm.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(
            std_thresh=2.6,
            max_thresh=10.0,
            pct_below_1sigma=42,
            pct_below_2sigma=86.0,
            pct_below_3sigma=90.0,
        ),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.87),
        tilt_err_limits=ErrorLimits(std_thresh=0.87, max_thresh=9.5),
        expected_start_time_offset=10.0,
    )


def test_standard_pos_bodyvel_ins_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_ins_bodyvel.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(
            std_thresh=1.6, max_thresh=5.0, pct_below_1sigma=42, pct_below_2sigma=86
        ),
        vel_err_limits=ErrorLimits(
            std_thresh=0.11,
            max_thresh=0.83,
            pct_below_1sigma=59,
            pct_below_2sigma=88,
            pct_below_3sigma=96,
        ),
        tilt_err_limits=ErrorLimits(
            std_thresh=1.7,
            max_thresh=12.0,
            pct_below_1sigma=53,
            pct_below_2sigma=88,
            pct_below_3sigma=97,
        ),
        expected_start_time_offset=10.0,
    )


def test_extras_pos_zerovel2d_ins_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/extras/pos_ins_zerovel2d.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.6),
        expected_start_time_offset=10.0,
    )


def test_standard_pos_ins_vel_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_vel_ins.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        # TODO: these limits are very high
        pos_err_limits=ErrorLimits(
            std_thresh=1.4,
            max_thresh=4.4,
            pct_below_1sigma=7,
            pct_below_2sigma=19,
            pct_below_3sigma=27,
        ),
        vel_err_limits=ErrorLimits(
            std_thresh=0.14,
            max_thresh=1.2,
            pct_below_1sigma=46,
            pct_below_2sigma=74,
            pct_below_3sigma=87,
        ),
        tilt_err_limits=ErrorLimits(
            std_thresh=1.5,
            max_thresh=5.4,
            pct_below_1sigma=39,
            pct_below_2sigma=65,
            pct_below_3sigma=75,
        ),
        expected_start_time_offset=10.0,
    )


def test_standard_posvel_ins_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/posvel_ins.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)

    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        # TODO: these limits are very high
        pos_err_limits=ErrorLimits(
            std_thresh=1.4,
            max_thresh=4.4,
            pct_below_1sigma=7,
            pct_below_2sigma=19,
            pct_below_3sigma=27,
        ),
        vel_err_limits=ErrorLimits(
            std_thresh=0.14,
            max_thresh=1.2,
            pct_below_1sigma=46,
            pct_below_2sigma=74,
            pct_below_3sigma=87,
        ),
        tilt_err_limits=ErrorLimits(
            std_thresh=1.5,
            max_thresh=5.4,
            pct_below_1sigma=39,
            pct_below_2sigma=65,
            pct_below_3sigma=75,
        ),
        expected_start_time_offset=10.0,
    )


def test_standard_outage_sim_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/outage_sim.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=233, max_thresh=1209),
        vel_err_limits=ErrorLimits(std_thresh=2.4, max_thresh=14.6),
        tilt_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=5.0),
        expected_start_time_offset=10.0,
    )


def test_standard_pos_ins_vsb_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/pos_ins_vsb.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.7),
        expected_start_time_offset=10.0,
    )


def test_advanced_pos_ins_ros_app() -> None:
    import pytest  # noqa: PLC0415

    # Only run this test if ros is installed
    pytest.importorskip('rosbag2_py')

    # Just run the app and ensure it doesn't crash. Don't validate the results, as the
    # ROS transport is not consistent enough.
    run_pntos_with_ros_transport(
        Path('pntos-cobra-apps/src/pntos/apps/advanced/pos_ins_ros.py'),
        Path(EXAMPLE_ROS_LOG),
        OUTPUT_BAG,
        validate=LoggingLevel.WARN,
    )


def test_ui_app() -> None:
    run_pntos_with_network_transport(
        Path('pntos-cobra-apps/src/pntos/apps/advanced/ui.py'),
        Path(EXAMPLE_LCM_LOG),
        OUTPUT_LOG,
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2584,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.7),
        expected_start_time_offset=10.0,
    )


def test_standard_direction_to_points_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/standard/direction_to_points.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(
            std_thresh=20.0,
            max_thresh=200.0,
            pct_below_1sigma=55,
            pct_below_2sigma=85,
            pct_below_3sigma=95,
        ),
        vel_err_limits=ErrorLimits(
            std_thresh=1.0,
            max_thresh=8.0,
            pct_below_1sigma=55,
            pct_below_2sigma=85,
            pct_below_3sigma=95,
        ),
        tilt_err_limits=ErrorLimits(
            std_thresh=0.6,
            max_thresh=3.6,
            pct_below_1sigma=55,
            pct_below_2sigma=85,
            pct_below_3sigma=95,
        ),
        expected_start_time_offset=10.0,
    )


def test_extras_pos_ins_advanced_controller_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/extras/pos_ins_advanced_controller.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2569,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.8, max_thresh=3.6),
        expected_start_time_offset=10.0,
    )


def test_extras_timing_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/extras/timing.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_time(OUTPUT_LOG.as_posix(), read_all=True)
    validate_time_results(
        log_data.data['/solution/pntos/time'],
        log_data.data['/timestamped/sensor/ublox_ZED_F9T/time'],
        2634,
        # errors are in units of nanoseconds
        ErrorLimits(std_thresh=8.1, max_thresh=27.2),
    )


def test_extras_pos_ins_python_inertial_app() -> None:
    run_pntos_with_log_transport(
        Path('pntos-cobra-apps/src/pntos/apps/extras/pos_ins_python_inertial.py'),
        [OUTPUT_LOG.as_posix()],
        validate=LoggingLevel.WARN,
    )
    log_data = read_pva(OUTPUT_LOG.as_posix(), read_all=True)
    validate_results(
        log_data.data[SOLUTION_CHANNEL],
        log_data.data[TRUTH_CHANNEL],
        num_points=2570,
        pos_err_limits=ErrorLimits(std_thresh=1.4, max_thresh=3.8, pct_below_1sigma=63),
        vel_err_limits=ErrorLimits(std_thresh=0.1, max_thresh=0.8),
        tilt_err_limits=ErrorLimits(std_thresh=0.81, max_thresh=3.5),
        expected_start_time_offset=10.0,
    )

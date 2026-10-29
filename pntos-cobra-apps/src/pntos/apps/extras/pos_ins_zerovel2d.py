#!/usr/bin/env python3

"""App to process IMU, position, and 2d zero-velocity measurements.

The zero-velocity measurements used in this app come not from an external sensor, but
are generated internally by a preprocessor at a specific interval. These measurements,
also called nonholonomic constraints, are derived from an assumption that a ground
vehicle does not slide laterally or lift vertically off of the ground.
"""

import sys

import numpy as np

# API imports
from pntos.api import (
    CommonPlugin,
    EstimateWithCovariance,
    EstimateWithCovarianceType,
    LoggingLevel,
)

# Import Cobra plugins and config structs
from pntos.cobra import (
    EkfFusionStrategyPlugin,
    LcmLogTransportPlugin,
    ManualHeadingAlignInitializationPlugin,
    StandardControllerPlugin,
    StandardFusionPlugin,
    StandardInertialPlugin,
    StandardLoggingPlugin,
    StandardOrchestrationPlugin,
    StandardPreprocessorPlugin,
    StandardRegistryPlugin,
    StandardStateModelingPlugin,
)
from pntos.cobra.config import (
    BaseConfig,
    ControllerConfig,
    FogmConfig,
    FogmStateBlockConfig,
    FusionEngineConfig,
    ImuConfig,
    ImuRotatorConfig,
    InertialConfig,
    LcmLogTransportConfig,
    ManualHeadingAlignmentConfig,
    PinsonBodyVelocityMPConfig,
    PinsonStateBlockConfig,
    PinsonWithNedFogmPositionMPConfig,
    StandardOrchestrationConfig,
    TimeAdjusterConfig,
    TimeBiasConfig,
)
from pntos.cobra.extras import AdvancedPreprocessorPlugin
from pntos.cobra.extras.config import ZeroVelocity2dGeneratorConfig
from pntos_cobra_datasets_lcm import EXAMPLE_LCM_LOG

EXPECTED_DT: float = 0.01
"""The expected delta-time between inertial messages, in seconds."""


def main() -> None:
    """Run the pos_ins_zerovel2d app."""
    OUTPUT_LOG = sys.argv[1] if len(sys.argv) > 1 else 'pntos_output.log'

    # Config setup
    C_imu_to_platform = (
        (0.99802515, 0.01772605, 0.06026269),
        (-0.01742059, 0.99983262, -0.00559042),
        (-0.0603517, 0.00452957, 0.9981669),
    )
    imu_model = ImuConfig(
        group='config/inertial_state',
        accel_bias_sigma=(2.4e-3, 2.4e-3, 2.4e-3),
        accel_bias_tau=(300.0, 300.0, 300.0),
        accel_random_walk_sigma=(3.887e-6, 3.887e-6, 3.887e-6),
        gyro_bias_sigma=(2e-4, 2e-4, 2e-4),
        gyro_bias_tau=(500.0, 500.0, 500.0),
        gyro_random_walk_sigma=(9.9e-4, 9.9e-4, 6.7e-5),
        accel_bias_initial_sigma=(0.072, 0.072, 0.072),
        gyro_bias_initial_sigma=(0.003, 0.003, 0.003),
    )
    my_config: list[BaseConfig] = [
        LcmLogTransportConfig(
            input_file=EXAMPLE_LCM_LOG,
            output_file=OUTPUT_LOG,
            channels_to_process=(
                '/sensor/vn-100/imu',
                '/sensor/ublox-ZED-F9T/position',
            ),
        ),
        ControllerConfig(),
        FusionEngineConfig(),
        StandardOrchestrationConfig(
            best_sol_channel='/solution/pntos/pva',
            imu_sol_channel='/solution/pntos-imu/pva',
            alignment_channels=('/sensor/ublox-ZED-F9T/position', '/sensor/vn-100/imu'),
            pinson_sb_config=PinsonStateBlockConfig(
                group='config/pinson_block',
                label='pinson15',
                imu_model=imu_model,
            ),
            additional_sb_configs=(
                FogmStateBlockConfig(
                    group='config/pos_fogm_block',
                    label='pos_sensor_error',
                    estimate_with_covariance=EstimateWithCovariance(
                        type=EstimateWithCovarianceType.EWC_GENERIC,
                        estimate=np.zeros((3,)),
                        covariance=(np.eye(3) * 9.0),
                    ),
                    fogm_model=FogmConfig(
                        group='config/pos_sensor_error',
                        sigma=(1.5, 1.5, 2.0),
                        tau=(300.0, 300.0, 200.0),
                    ),
                ),
            ),
            mp_configs=(
                PinsonWithNedFogmPositionMPConfig(
                    group='config/pos_measurement_processor',
                    label='pos',
                    channel='/sensor/ublox-ZED-F9T/position',
                    state_block_labels=('pinson15', 'pos_sensor_error'),
                    lever_arm=(-0.50, 0.38, -0.05),
                ),
                PinsonBodyVelocityMPConfig(
                    group='config/zerovel2d_measurement_processor',
                    label='zerovel',
                    channel='/generated/zero/velocity2d',
                    state_block_labels=('pinson15',),
                    lever_arm=(0.0, 0.0, 0.0),
                    orientation=(1.0, 0.0, 0.0, 0.0),
                ),
            ),
            inertial_config=InertialConfig(
                group='config/inertial',
                expected_dt=EXPECTED_DT,
                channels=('/sensor/vn-100/imu',),
                C_imu_to_platform=C_imu_to_platform,
                inertial_buffer_length=10.0,
            ),
            alignment_config=ManualHeadingAlignmentConfig(
                group='config/default/alignment',
                static_time=10.0,
                imu_model=imu_model,
                heading=0.06895795874629593,
                heading_sigma=0.02236067977,
            ),
            preprocessor_configs=(
                ImuRotatorConfig(
                    group='config/imu_rotator',
                    channels=('/sensor/vn-100/imu',),
                    C_imu_to_platform=C_imu_to_platform,
                ),
                TimeAdjusterConfig(
                    group='config/time_adjuster',
                    channels=('/sensor/vn-100/imu',),
                    expected_dt_nsec=int(EXPECTED_DT * 1e9),
                ),
                TimeBiasConfig(
                    group='config/time_bias',
                    channels=('/sensor/ublox-ZED-F9T/position',),
                    time_bias=int(0.15 * 1e9),
                ),
                ZeroVelocity2dGeneratorConfig(
                    group='config/pseudovel_generator',
                    channels=('/sensor/ublox-ZED-F9T/position',),
                    trigger_dt_sec=30.0,
                    lateral_vel_sigma=0.5,
                    vertical_vel_sigma=1.0,
                    output_channel='/generated/zero/velocity2d',
                ),
            ),
        ),
    ]
    # End Config

    # Instantiate all of our plugins
    controller = StandardControllerPlugin('Cobra Standard Controller Plugin')
    plugins: list[CommonPlugin] = [
        LcmLogTransportPlugin('Cobra LCM Log Transport Plugin'),
        EkfFusionStrategyPlugin('Cobra EKF Fusion Strategy Plugin'),
        StandardFusionPlugin('Cobra Standard Fusion Plugin'),
        StandardStateModelingPlugin('Cobra Standard State Modeling Plugin'),
        StandardInertialPlugin('Cobra Standard Inertial Plugin'),
        ManualHeadingAlignInitializationPlugin(
            'Cobra Manual Heading Static Align Initialization Plugin'
        ),
        StandardLoggingPlugin(
            'Cobra Standard Logging Plugin',
            global_log_level=LoggingLevel.INFO,  # Switch to `DEBUG` for more informative log output
        ),
        StandardRegistryPlugin('Cobra Standard Registry Plugin', config=my_config),
        StandardPreprocessorPlugin('Cobra Standard Preprocessor Plugin'),
        StandardOrchestrationPlugin('Cobra Standard Orchestration Plugin'),
        AdvancedPreprocessorPlugin('Cobra Extras Preprocessor Plugin'),
    ]

    # Start the controller, and pass it all of the other plugins to use
    controller.init_plugin()
    controller.take_control(plugins)


if __name__ == '__main__':
    main()

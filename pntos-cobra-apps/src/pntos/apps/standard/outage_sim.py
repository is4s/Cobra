#!/usr/bin/env python3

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
    AltitudeMPConfig,
    BarometerToAltitudeConfig,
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
    OutageConfig,
    PinsonStateBlockConfig,
    PinsonVelocityMPConfig,
    PinsonWithNedFogmPositionMPConfig,
    StandardOrchestrationConfig,
    TimeAdjusterConfig,
    TimeBiasConfig,
)
from pntos_cobra_datasets_lcm import EXAMPLE_LCM_LOG

EXPECTED_DT: float = 0.01
"""The expected delta-time between inertial messages, in seconds."""


def main() -> None:
    """Run the outage_sim app."""
    OUTPUT_LOG = sys.argv[1] if len(sys.argv) > 1 else 'pntos_output.log'
    POS_LEVER_ARM = (-0.50, 0.38, -0.05)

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
                # '/sensor/bmp388/baro_pressure',   # uncomment me to use a baro update
                # '/sensor/ublox-ZED-F9T/velocity', # uncomment me to use a velocity update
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
                FogmStateBlockConfig(
                    group='config/alt_fogm_block',
                    label='alt_fogm',
                    estimate_with_covariance=EstimateWithCovariance(
                        type=EstimateWithCovarianceType.EWC_GENERIC,
                        estimate=np.zeros((1,)),
                        covariance=(np.array([[100.0**2]])),
                    ),
                    fogm_model=FogmConfig(
                        group='config/alt_sensor_error',
                        sigma=(100.0,),
                        tau=(3600.0,),
                    ),
                ),
            ),
            mp_configs=(
                PinsonWithNedFogmPositionMPConfig(
                    group='config/pos_measurement_processor',
                    label='pos',
                    channel='/sensor/ublox-ZED-F9T/position',
                    state_block_labels=('pinson15', 'pos_sensor_error'),
                    lever_arm=POS_LEVER_ARM,
                ),
                AltitudeMPConfig(
                    group='config/alt_measurement_processor',
                    label='alt',
                    channel='/sensor/bmp388/altitude',
                    state_block_labels=('pinson15', 'alt_fogm'),
                    lever_arm=(0.0, 0.0, 1.0),
                ),
                PinsonVelocityMPConfig(
                    group='config/vel_measurement_processor',
                    label='vel',
                    channel='/sensor/ublox-ZED-F9T/velocity',
                    state_block_labels=('pinson15',),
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
                lever_arm=POS_LEVER_ARM,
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
                    channels=(
                        '/sensor/ublox-ZED-F9T/position',
                        '/sensor/ublox-ZED-F9T/velocity',
                    ),
                    time_bias=int(0.15 * 1e9),
                ),
                BarometerToAltitudeConfig(
                    group='config/pressure_to_alt',
                    channels=('/sensor/bmp388/baro_pressure',),
                    alt_sigma=30.0,
                ),
                OutageConfig(
                    group='config/pos_outage',
                    channels=('/sensor/ublox-ZED-F9T/position',),
                    start_time=1000.0,
                    end_time=1600.0,
                ),
            ),
            max_prop_interval=1.0,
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
    ]

    # Start the controller, and pass it all of the other plugins to use
    controller.init_plugin()
    controller.take_control(plugins)


if __name__ == '__main__':
    main()

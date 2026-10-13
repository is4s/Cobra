#!/usr/bin/env python3
"""Run timing filter."""

import sys

import numpy as np

# API imports
from pntos.api import (
    CommonPlugin,
    EstimateWithCovariance,
    EstimateWithCovarianceType,
)

# Import Cobra plugins and config structs
from pntos.cobra import (
    EkfFusionStrategyPlugin,
    LcmLogTransportPlugin,
    StandardControllerPlugin,
    StandardFusionPlugin,
    StandardLoggingPlugin,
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
    LcmLogTransportConfig,
)
from pntos.cobra.extras import (
    AdvancedPreprocessorPlugin,
    AdvancedStateModelingPlugin,
    TimingOrchestrationPlugin,
)
from pntos.cobra.extras.config import (
    ClockErrorStateBlockConfig,
    TimeStandardPreprocessorConfig,
    TimingInputConfig,
    TimingOrchestrationConfig,
)
from pntos_cobra_datasets_lcm import EXAMPLE_LCM_TIMING_LOG


def main() -> None:
    """Run the timing filter app."""
    OUTPUT_LOG = sys.argv[1] if len(sys.argv) > 1 else 'pntos_output.log'

    my_config: list[BaseConfig] = [
        ControllerConfig(publish_interval=0.99),
        FusionEngineConfig(),
        LcmLogTransportConfig(
            input_file=EXAMPLE_LCM_TIMING_LOG,
            output_file=OUTPUT_LOG,
        ),
        TimingOrchestrationConfig(
            group='config/timing_filter',
            reference_clock=ClockErrorStateBlockConfig(
                group='config/timing_filter/reference_clock',
                label='reference',
                estimate_with_covariance=EstimateWithCovariance(
                    EstimateWithCovarianceType.EWC_GENERIC,
                    estimate=np.zeros((3, 1)),
                    covariance=np.diag(np.square([1e-5, 6e-9, 0.0])),
                ),
                h_0=3e-20,
                h_neg2=5e-27,
                q3=0.0,
            ),
            inputs=(
                TimingInputConfig(
                    group='config/timing_filter/ublox',
                    measurement_channel='/timestamped/sensor/ublox_ZED_F9T/time',
                    measurement_noise_sigma=2e-8,
                    measurement_processor_label='ublox_gps',
                    coordinated=True,
                    sb_config=FogmStateBlockConfig(
                        group='config/timing_filter/ublox',
                        label='ublox',
                        estimate_with_covariance=EstimateWithCovariance(
                            EstimateWithCovarianceType.EWC_GENERIC,
                            estimate=np.zeros((1, 1)),
                            covariance=np.array([[3e-8**2]]),
                        ),
                        fogm_model=FogmConfig(
                            'config_timing_filter/ublox', sigma=(3e-8,), tau=(90.0,)
                        ),
                    ),
                ),
                TimingInputConfig(
                    group='config/timing_filter/sitime',
                    measurement_channel='/timestamped/sitime/time',
                    measurement_noise_sigma=2e-8,
                    measurement_processor_label='uncoor_1',
                    coordinated=False,
                    sb_config=ClockErrorStateBlockConfig(
                        group='config/timing_filter/sitime',
                        label='sitime711',
                        estimate_with_covariance=EstimateWithCovariance(
                            EstimateWithCovarianceType.EWC_GENERIC,
                            estimate=np.zeros((3, 1)),
                            covariance=np.diag(np.square([1e-5, 6e-9, 0.0])),
                        ),
                        h_0=3e-20,
                        h_neg2=5e-27,
                        q3=0.0,
                    ),
                ),
            ),
            preprocessors=(
                TimeStandardPreprocessorConfig(
                    group='config/time_standard',
                    channels=('/timestamped/.+',),
                    regex=True,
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
        AdvancedStateModelingPlugin('Cobra Advanced State Modeling Plugin'),
        StandardLoggingPlugin('Cobra Standard Logging Plugin'),
        StandardPreprocessorPlugin('Cobra Preprocessor Plugin'),
        TimingOrchestrationPlugin('Cobra Timing Orchestration Plugin'),
        StandardRegistryPlugin('Cobra Standard Registry Plugin', config=my_config),
        AdvancedPreprocessorPlugin('Cobra Advanced Preprocessor Plugin'),
    ]

    # Start the controller, and pass it all of the other plugins to use
    controller.init_plugin()
    controller.take_control(plugins)


if __name__ == '__main__':
    main()

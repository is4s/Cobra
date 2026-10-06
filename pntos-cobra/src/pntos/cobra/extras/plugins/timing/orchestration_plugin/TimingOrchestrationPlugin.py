"""Timing Filter Orchestration Plugin."""

from math import modf

import numpy as np
from aspn23 import (
    MeasurementTime,
    MeasurementTimeDifference,
    MeasurementTimeDifferenceErrorModel,
    MeasurementTimeErrorModel,
    TypeHeader,
    TypeTimestamp,
)
from numpy import float64
from numpy.typing import NDArray
from pntos.api import (
    CommonPlugin,
    LoggingLevel,
    Mediator,
    Message,
    MessageStreamConfig,
    OrchestrationPlugin,
    StandardFusionEngine,
    StandardFusionStrategy,
    StandardStateModelProvider,
)
from pntos.cobra.config import StateBlockConfig, config_from_registry
from pntos.cobra.extras.config import (
    TimingInputConfig,
    TimingOrchestrationConfig,
)
from pntos.cobra.extras.internal import PreprocessorManager
from pntos.cobra.utils import sort_plugins_dataclass, validate_plugins
from typing_extensions import override


class TimingOrchestrationPlugin(OrchestrationPlugin):
    """
    Timing Filter Orchestration Plugin.

    Initializes the timing filter defined by the user in timing_filter.cfg.
    Expects a single state block of type `clock_error` from the `ClockStateModelingPlugin`.
    Expects a single measurement processor of type `time` from the
    `ClockStateModelingPlugin`.
    """

    preprocessor_manager: PreprocessorManager | None

    def __init__(self, identifier: str) -> None:
        self.identifier = identifier
        self.chan_to_mp_map = {}
        self.send_offset_message = False
        self.msg_counter = 0
        self.processed_first_msg = False
        self.init_bias_ns = None
        self.published_message = False
        self.filter_initialized = False
        self.preprocessor_manager = None

    @override
    def init_plugin(
        self,
        plugin_resources_location: str | None = None,
        mediator: Mediator | None = None,
    ) -> None:
        assert mediator is not None
        self.mediator = mediator

    def add_clock_block(
        self,
        clock_model_provider: StandardStateModelProvider,
        block_index: int,
        config: StateBlockConfig,
    ) -> None:
        # Add clock bias or FOGM block to fusion engine
        block_label = config.label
        clock_error_block = clock_model_provider.new_block(
            block_index, self.fusion_engine, block_label, config.group
        )
        if config.estimate_with_covariance is None:
            self.mediator.log_message(
                LoggingLevel.ERROR,
                'Config passed to add_clock_block does not have ewc.',
            )
            return
        if clock_error_block is None:
            self.mediator.log_message(
                LoggingLevel.ERROR, 'Failed to create new clock bias block.'
            )
            return

        self.fusion_engine.add_state_block(
            clock_error_block, config.estimate_with_covariance
        )

    def add_clock_processor(
        self,
        clock_model_provider: StandardStateModelProvider,
        mp_index: int,
        config: TimingInputConfig,
        sb_labels: list[str],
    ) -> None:
        # Add time MP to fusion engine
        processor_label = config.measurement_processor_label
        channel = config.measurement_channel
        processor_label = config.measurement_processor_label
        processor = clock_model_provider.new_processor(
            mp_index,
            self.fusion_engine,
            processor_label,
            sb_labels,
            config.group,
        )
        if processor is None:
            self.mediator.log_message(
                LoggingLevel.ERROR, 'Failed to create new processor.'
            )
            return
        self.fusion_engine.add_measurement_processor(processor)
        self.chan_to_mp_map[channel] = processor_label

    @override
    def init_orchestration_plugin(
        self, plugins: list[CommonPlugin] | None, stream_config: MessageStreamConfig
    ) -> None:
        assert plugins is not None
        self.plugins = plugins
        stream_config.sequenced_stream_all(True)

        # Set the filter to waiting
        self.update_timing_filter_status('WAITING')

        sorted_plugins = sort_plugins_dataclass(plugins)
        if not validate_plugins(
            sorted_plugins,
            self.mediator.log_message,
            fusion_plugins=(1, 1),
            fusion_strategy_plugins=(1, 1),
            state_modeling_plugins=(1, 2),
            preprocessor_plugins=(2, 2),
        ):
            return

        # Initialize the fusion engine
        fusion_plugin = sorted_plugins.fusion_plugins[0]
        fusion_engine = fusion_plugin.new_fusion_engine(StandardFusionEngine)

        if fusion_engine is None:
            return

        self.fusion_engine = fusion_engine

        fusion_strategy = sorted_plugins.fusion_strategy_plugins[0].new_fusion_strategy(
            StandardFusionStrategy
        )

        if fusion_strategy is None:
            return

        self.fusion_engine.strategy = fusion_strategy

        # Initialize clock state model provider
        gps_ins_plugin = sorted_plugins.state_modeling_plugins[0]
        gps_ins_provider = gps_ins_plugin.new_state_model_provider(
            StandardStateModelProvider
        )

        if gps_ins_provider is None:
            self.mediator.log_message(
                LoggingLevel.ERROR, 'Failed to create gps_ins_provider.'
            )
            return

        clock_model_plugin = sorted_plugins.state_modeling_plugins[1]
        clock_model_provider = clock_model_plugin.new_state_model_provider(
            StandardStateModelProvider
        )

        if clock_model_provider is None:
            self.mediator.log_message(
                LoggingLevel.ERROR, 'Failed to create clock_model_provider.'
            )
            return

        # Get parameters from registry
        config = config_from_registry(
            TimingOrchestrationConfig, self.mediator, 'config/timing_filter'
        )
        assert config is not None
        self.offset_value_ns = config.output_offset_ns

        assert clock_model_provider.block_identifiers is not None
        assert clock_model_provider.processor_identifiers is not None
        assert gps_ins_provider.block_identifiers is not None

        mp_index = clock_model_provider.processor_identifiers.index('time')
        fogm_sb_index = gps_ins_provider.block_identifiers.index('fogm')
        clk_err_sb_index = clock_model_provider.block_identifiers.index('clock_error')

        if config.reference_clock.estimate_with_covariance is None:
            self.mediator.log_message(
                LoggingLevel.ERROR,
                f'Missing initial EstimateWithCovariance for reference clock state block with label {config.reference_clock.label}',
            )
            return

        self.num_ref_clock_error_states = (
            config.reference_clock.estimate_with_covariance.estimate.size
        )

        self.add_clock_block(
            clock_model_provider, clk_err_sb_index, config.reference_clock
        )

        # Add MP and FOGM/ClockError SB to fusion engine for each input
        for input_config in config.inputs:
            sb_labels = [config.reference_clock.label]
            if input_config.sb_config is not None:
                sb_labels.append(input_config.sb_config.label)
                if input_config.coordinated:
                    block_index = fogm_sb_index
                    provider = gps_ins_provider
                else:
                    block_index = clk_err_sb_index
                    provider = clock_model_provider
                self.add_clock_block(provider, block_index, input_config.sb_config)
            self.add_clock_processor(
                clock_model_provider, mp_index, input_config, sb_labels
            )

        self.tf_batch = self.mediator.registry.batch_start('timing_filter')
        self.tf_batch.batch_end()

        self.mediator.log_message(
            LoggingLevel.INFO, 'Timing filter initialization complete.'
        )

        # Set up preprocessor manager if defined, otherwise ignore preprocessing workflow
        if config.preprocessors is not None:
            self.preprocessor_manager = PreprocessorManager(
                sorted_plugins.preprocessor_plugins,
                config.preprocessors,
                self.mediator,
            )

    @override
    def shutdown_plugin(self) -> None:
        pass

    def initialize_filter(self, aspn_msg: MeasurementTime) -> None:
        """
        Initialize the fusion engine time with the time of the given message.

        aspn_msg - MeasurementTime message.
        """
        self.fusion_engine.time = aspn_msg.time_of_validity
        self.filter_initialized = True
        self.first_time_ns = aspn_msg.time_of_validity.elapsed_nsec
        self.tf_batch.batch_restart()
        self.tf_batch['first_msg_time'] = self.first_time_ns * 1e-9
        self.tf_batch.batch_end()
        self.update_timing_filter_status('INITIALIZED')

    @override
    def process_pntos_message(self, message: Message, sequenced: bool) -> None:
        if self.preprocessor_manager is not None:
            preprocessed_messages = self.preprocessor_manager.preprocess_message(
                message
            )
        else:
            preprocessed_messages = [message]

        if preprocessed_messages is None:
            return

        # Assume only 1 message to process
        assert len(preprocessed_messages) == 1
        message = preprocessed_messages[0]

        # Check that the message is listed in the expected channels for the filter
        if message.source_identifier not in self.chan_to_mp_map:
            return

        mp_label = self.chan_to_mp_map[message.source_identifier]

        aspn_msg = message.wrapped_message
        if not isinstance(aspn_msg, MeasurementTime):
            self.mediator.log_message(
                LoggingLevel.WARN,
                f'Cannot process message of type {type(aspn_msg)}. Expected MeasurementTime message.',
            )
            return

        # Initialize the filter if it hasn't been initialized yet
        meas_time = aspn_msg.time_of_validity
        if not self.filter_initialized:
            self.initialize_filter(aspn_msg)

        filter_time = self.fusion_engine.time
        if meas_time.elapsed_nsec < filter_time.elapsed_nsec:
            self.mediator.log_message(
                LoggingLevel.WARN,
                f'Unable to propagate filter. Measurement at time {meas_time.elapsed_nsec / 1e9:.9f} is behind filter time of {filter_time.elapsed_nsec / 1e9:.9f}.',
            )
            return

        # Propagate to current time and update the the filter with the provided measurement
        self.fusion_engine.propagate(meas_time)
        self.fusion_engine.update(mp_label, message)

    @property
    @override
    def filter_description_list(self) -> list[str]:
        return ['DEFAULT_BEST_ASPN_MEASUREMENT_TIME_DIFFERENCE_ESTIMATE']

    def get_propagated_x_and_p(
        self, propagation_time: TypeTimestamp
    ) -> tuple[NDArray[float64], NDArray[float64]] | None:
        """Returns the propagated estimate and covariance given the propagation time tag."""
        sb_labels = self.fusion_engine.state_block_labels

        if sb_labels is None:
            self.mediator.log_message(LoggingLevel.ERROR, 'State block labels missing.')
            return None

        prop_x_and_p = self.fusion_engine.peek_ahead(propagation_time, sb_labels)
        if prop_x_and_p is None:
            return None
        prop_x = np.array(prop_x_and_p.estimate)
        num_states = prop_x.size
        prop_P = np.reshape(prop_x_and_p.covariance, (num_states, num_states))

        return prop_x, prop_P

    @override
    def request_solutions(  # noqa: PLR0915
        self,
        solution_times: list[TypeTimestamp],
        filter_description: str | None = None,
    ) -> list[Message | None] | None:
        """
        Provide the filter's clock bias estimate at the specified time.

        This is called by the pntOS system when it wants an updated position,
        velocity, and attitude from the filtering algorithms.

        Implements C API PntosOrchestrationPlugin.request_pva.
        See documentation in api/include/pntos/plugins/orchestration.h for
        more information.
        """
        time = solution_times[0]

        # Check if the filter has set the initial bias value. The initial bias
        # of the reference clock relative to the first
        # MeasurementTime measurement will be set via the registry
        # from the measurement processor upon ingesting the first measurement.
        if self.init_bias_ns is None:
            self.tf_batch.batch_restart()
            if 'init_bias_nsec' not in self.tf_batch:
                self.tf_batch.batch_end()
                # Initial bias has not been set by measurement processor
                return None
            self.init_bias_ns = self.tf_batch['init_bias_nsec']
            self.tf_batch.batch_end()

        # Collect the current filter estimate and covariance
        sb_labels = self.fusion_engine.state_block_labels
        if sb_labels is None:
            self.mediator.log_message(LoggingLevel.ERROR, 'State block labels missing.')
            return None
        x_and_p = self.fusion_engine.generate_x_and_p(sb_labels)
        assert x_and_p is not None
        estimate = np.array(x_and_p.estimate)
        num_states = estimate.size
        covariance = np.reshape(x_and_p.covariance, (num_states, num_states))

        filter_time = self.fusion_engine.time

        # Check if the filter time is behind, ahead, or at the requested time
        if not self.published_message:
            # NOTE: pntos mediator needs a message output to initialize the time tags on the
            # pva requests. The initial requested_time is invalid, so when the filter is ready,
            # just return the current filter state.
            self.published_message = True
            msg_time = filter_time
        elif filter_time.elapsed_nsec < time.elapsed_nsec:
            # Peek Ahead
            propagated_x_and_p = self.get_propagated_x_and_p(time)

            if propagated_x_and_p is None:
                self.mediator.log_message(LoggingLevel.WARN, 'Unable to peek ahead.')
                return None

            estimate, covariance = propagated_x_and_p
            msg_time = time
        else:
            # At or behind filter time
            if filter_time.elapsed_nsec > time.elapsed_nsec:
                self.mediator.log_message(
                    LoggingLevel.WARN,
                    f'request_solutions called with time {time}, but filter is already at time {filter_time}. Sending the current filter solution.',
                )
            msg_time = filter_time

        # Get clock bias estimate in nanoseconds and attosec
        sub_ns, clock_correction_ns = modf(estimate[0] * 1e9)
        clock_correction_ns = int(clock_correction_ns)
        clock_correction_attosec = int(sub_ns * 1e9)

        est_ns = estimate * 1e9
        sigma_ns = np.sqrt(np.diag(covariance)) * 1e9

        # Add back in the initial bias for the output
        total_clock_correction_ns = clock_correction_ns + self.init_bias_ns  # ty: ignore[unsupported-operator]
        corr_ns_with_offset = total_clock_correction_ns + self.offset_value_ns

        # aspn msg fillers TODO: are these right? Should be, if
        # time_of_validity in time message is supposed to be reference clock,
        # and elapsed_sec is supposed to be TAI.
        clock_id1 = 1
        clock_id2 = 0
        digits_of_precision = 9
        # get combined vector of states and corresponding sigmas (alternating)
        error_model_params = np.column_stack([est_ns, sigma_ns]).ravel()
        bias_msg = MeasurementTimeDifference(
            TypeHeader(0, 0, 0, 0),
            msg_time,
            0,  # Filter time doesn't have attosec-level precision
            clock_id1,
            clock_id2,
            corr_ns_with_offset,
            clock_correction_attosec,
            digits_of_precision,
            covariance[0, 0],
            MeasurementTimeDifferenceErrorModel.NONE,
            error_model_params,
            [],
        )
        output_message = Message(bias_msg, '/solution/pntos/time_diff')

        # Publish corrected ref clock time
        time_msg = MeasurementTime(
            TypeHeader(0, 0, 0, 0),
            msg_time,
            0,  # Filter time doesn't have attosec-level precision
            np.array([clock_id1]),
            np.array([msg_time.elapsed_nsec + corr_ns_with_offset]),
            np.array([0]),
            digits_of_precision,
            np.array([[covariance[0, 0]]]),
            MeasurementTimeErrorModel.NONE,
            error_model_params,
            [],
        )
        self.mediator.broadcast_aspn_message(
            Message(time_msg, '/solution/pntos/time'), None, '/solution/pntos/time'
        )

        self.tf_batch.batch_restart()
        bias = total_clock_correction_ns
        data = np.array(
            [
                (msg_time.elapsed_nsec - self.first_time_ns) * 1e-9,
                total_clock_correction_ns,
            ]
        )
        self.tf_batch['clock_bias_nsec'] = data
        data[1] = bias + sigma_ns[0]
        self.tf_batch['bias_sigma+'] = data
        data[1] = bias - sigma_ns[0]
        self.tf_batch['bias_sigma-'] = data

        data[1] = est_ns[1]
        self.tf_batch['drift_nsec_per_sec'] = data
        data[1] = est_ns[1] + sigma_ns[1]
        self.tf_batch['drift_sigma+'] = data
        data[1] = est_ns[1] - sigma_ns[1]
        self.tf_batch['drift_sigma-'] = data

        if self.num_ref_clock_error_states == 3:  # noqa: PLR2004
            data[1] = est_ns[2]
            self.tf_batch['drift_rate_nsec_per_sec2'] = data
            data[1] = est_ns[2] + sigma_ns[2]
            self.tf_batch['drift_rate_sigma+'] = data
            data[1] = est_ns[2] - sigma_ns[2]
            self.tf_batch['drift_rate_sigma-'] = data

        data[1] = clock_correction_ns * 1e-9
        self.tf_batch['clock_bias - init_bias'] = data

        # If offset applied to filter solution, also send out message with no offset
        if self.offset_value_ns != 0:
            offset_msg = MeasurementTimeDifference(
                TypeHeader(0, 0, 0, 0),
                msg_time,
                0,
                clock_id1,
                clock_id2,
                total_clock_correction_ns,
                clock_correction_attosec,
                digits_of_precision,
                covariance[0, 0],
                MeasurementTimeDifferenceErrorModel.NONE,
                error_model_params,
                [],
            )
            self.mediator.broadcast_aspn_message(
                Message(offset_msg, '/solution/pntos_no_offset/time_diff'),
                None,
                '/solution/pntos_no_offset/time_diff',
            )
            time_msg = MeasurementTime(
                TypeHeader(0, 0, 0, 0),
                msg_time,
                0,  # Filter time doesn't have attosec-level precision
                np.array([clock_id1]),
                np.array([msg_time.elapsed_nsec + total_clock_correction_ns]),
                np.array([0]),
                digits_of_precision,
                np.array([[covariance[0, 0]]]),
                MeasurementTimeErrorModel.NONE,
                error_model_params,
                [],
            )
            self.mediator.broadcast_aspn_message(
                Message(time_msg, '/solution/pntos_no_offset/time'),
                None,
                '/solution/pntos_no_offset/time',
            )
            data = np.array(
                [
                    msg_time.elapsed_nsec * 1e-9,
                    (corr_ns_with_offset - self.init_bias_ns) * 1e-9,
                ]
            )
            self.tf_batch['clock_bias_offset - init_bias'] = data

        self.tf_batch.batch_end()

        return [output_message]

    def update_timing_filter_status(self, new_status: str) -> None:
        """
        Update filter status in Registry plugin.

        The Viper UI Devconsole displays the filter status based on a
        the value of a key in the registry.
        """
        self.status = new_status
        if self.mediator is not None:
            kvs = self.mediator.registry.batch_start('status')
            kvs['Timing Filter'] = new_status
            kvs.batch_end()

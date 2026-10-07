"""
TimeMeasurementProcessor.

Measurement Processor that processes
the MeasurementTime messages. The processor generates time difference
measurements from the MeasurementTime to update clock bias and drift states.
"""

from typing import Any

import numpy as np
from aspn23 import MeasurementTime
from numpy import float64
from numpy.typing import NDArray
from pntos.api import (
    EstimateWithCovariance,
    GenXandP,
    LoggingLevel,
    Mediator,
    Message,
    StandardFusionEngine,
    StandardMeasurementModel,
    StandardMeasurementProcessor,
)
from typing_extensions import override


class TimeMeasurementProcessor(StandardMeasurementProcessor):
    def __init__(
        self,
        mediator: Mediator,
        label: str,
        state_block_labels: list[str],
        measurement_noise_sigma: float | None,
        input_offset_ns: int,
        residual_monitoring_threshold: float | None,
        coordinated: bool,
        fusion_engine: StandardFusionEngine,
    ) -> None:
        self.label = label
        self.state_block_labels = state_block_labels
        self.mediator = mediator
        self.residual_monitoring_threshold = residual_monitoring_threshold
        self.measurement_noise_sigma = measurement_noise_sigma
        self.constant_input_bias = input_offset_ns
        self.coordinated = coordinated
        self.fusion_engine = fusion_engine

        self.init_ref_bias = None  # initial ref clock bias
        self.init_input_bias = None  # initial input bias (if uncoordinated)
        if self.coordinated:
            self.init_input_bias = 0
        self.num_ref_block_states = None

        self.tf_batch = self.mediator.registry.batch_start('timing_filter')
        self.tf_batch.batch_end()

    def __deepcopy__(self, memo: dict[int, Any]) -> 'TimeMeasurementProcessor':
        new = TimeMeasurementProcessor(
            self.mediator,
            self.label,
            self.state_block_labels,
            self.measurement_noise_sigma,
            self.constant_input_bias,
            self.residual_monitoring_threshold,
            self.coordinated,
            self.fusion_engine,
        )
        new.num_ref_block_states = self.num_ref_block_states
        new.init_input_bias = self.init_input_bias
        new.init_ref_bias = self.init_ref_bias

        return new

    @override
    def receive_aux_data(self, aux: list[Message | None]) -> None:
        pass

    @override
    def generate_model(
        self, message: Message, gen_x_and_p_func: GenXandP
    ) -> StandardMeasurementModel | None:
        measurement = message.wrapped_message

        # Check if the message is an MeasurementTime
        if not isinstance(measurement, MeasurementTime):
            raise ValueError(
                f'[TIMING FILTER] [WARN]: {type(measurement)} from channel ',
                message.source_identifier,
                ' passed to',
                self.label,
                ',\
                 but message must be a MeasurementTime.',
            )

        # Calculate the measurement for the filter to process Free running
        # clock
        free_running_time = measurement.time_of_validity.elapsed_nsec

        # Disciplined clock
        disc_time = int(measurement.elapsed_nsec[0])

        # Generate the time difference measurement (Don't convert to double or
        # we will lose precision since this value is likely very large)
        delta_time_ns = disc_time - free_running_time

        # Subtract off constant input bias
        delta_time_ns -= self.constant_input_bias

        # If this is the first measurement, generate the initial bias (s) of
        # the free running clock relative to the disciplined clock, and set
        # this value in the registry to be used by the orchestration plugin and
        # any other MPs.
        if self.init_ref_bias is None:
            self.tf_batch.batch_restart()
            if 'init_bias_nsec' in self.tf_batch:
                self.init_ref_bias = self.tf_batch['init_bias_nsec']

            # Only initialize ref clock bias using coordinated input
            elif self.coordinated:
                self.tf_batch['init_bias_nsec'] = delta_time_ns
                self.init_ref_bias = delta_time_ns
            else:
                # Cannot generate model for uncoordinated input if initial ref
                # clock bias isn't set.
                self.tf_batch.batch_end()
                return None

            self.tf_batch.batch_end()

        # Subtract initial ref clock bias
        delta_time_ns -= self.init_ref_bias  # ty: ignore[unsupported-operator]

        # Subtract off initial uncoordinated clock bias (will be 0 for coordinated inputs)
        if self.init_input_bias is None:
            self.init_input_bias = delta_time_ns
        delta_time_ns -= self.init_input_bias

        delta_time_sec = delta_time_ns * 1e-9

        # Add attosec
        # Note: if we add in attoseconds before subtracting off the initial
        # biases, then we will likely lose precision, so we add it in here.
        diff_attosec = (
            int(measurement.elapsed_attosec[0]) - measurement.time_of_validity_attosec
        )
        delta_time_sec += diff_attosec * 1e-18
        z = np.array([[delta_time_sec]])

        # H can have between 3 and 6 columns since we may have a 2- or 3-state
        # clock bias block to track the reference clock bias, and we may have a
        # 1-state FOGM bias block or a 2- or 3-state clock bias block to track
        # the input clock bias.
        x_and_p = gen_x_and_p_func(self.state_block_labels)
        assert x_and_p is not None
        H = np.zeros((1, x_and_p.estimate.size))
        # Reference clock bias state
        H[0, 0] = 1.0
        if len(self.state_block_labels) == 2:  # noqa: PLR2004
            # Input FOGM or clock bias state
            if self.num_ref_block_states is None:
                ref_block_est = self.fusion_engine.get_state_block_estimate(
                    self.state_block_labels[0]
                )
                if ref_block_est is None:
                    return None
                self.num_ref_block_states = ref_block_est.size
            H[0, self.num_ref_block_states] = -1.0

        # Use the measurement noise covariance or the user defined covariance
        R = measurement.covariance
        if self.measurement_noise_sigma is not None:
            R = np.array([[self.measurement_noise_sigma**2]])

        # Publish the time difference to the registry
        self.tf_batch.batch_restart()
        self.tf_batch[f'{self.label} time difference'] = np.array(
            [
                free_running_time * 1e-9,
                delta_time_sec,
            ]
        )
        self.tf_batch.batch_end()

        # Check measurement for residual error, if passes, then provide the measurement model
        if self._pass_residual_monitoring(free_running_time / 1e9, z, x_and_p, H, R):

            def h(x: NDArray[float64]) -> NDArray[float64]:
                return H @ x

            return StandardMeasurementModel(z, h, H, R)
        return None

    def _pass_residual_monitoring(
        self,
        time: float,
        z: NDArray[float64],
        x_and_p: EstimateWithCovariance,
        H: NDArray[float64],
        R: NDArray[float64],
    ) -> bool:
        """Perform residual monitoring on the current measurement.

        Args:
            time: The current measurement time (seconds)
            z: The current measurement vector
            x_and_p: The current state estimate and covariance
            H: The current measurement Jacobian, used to compute predicted measurement via `H @ x`
            R: The current measurement covariance matrix

        Returns:
            bool: True if residual monitoring test passed, False otherwise (if residual exceeds threshold)
        """
        if not self.residual_monitoring_threshold:
            return True
        x = x_and_p.estimate
        P = x_and_p.covariance

        # Calculate the residual
        exp_z = H @ x
        resid = abs(exp_z - z)
        residual_cov = H @ P @ H.T + R[0, 0]

        # Check residual against threshold
        integrity_threshold = (
            np.sqrt(residual_cov[0, 0]) * self.residual_monitoring_threshold
        )
        if resid >= integrity_threshold:
            num_sigmas = resid[0][0] / np.sqrt(residual_cov[0, 0])
            self.mediator.log_message(
                LoggingLevel.WARN,
                f'Residual monitoring for MP {self.label} rejected measurement at time {time:.9f}. Residual of {resid[0][0]:.2e} ({num_sigmas:.2f} sigma) exceeds threshold of {integrity_threshold:.2e} ({self.residual_monitoring_threshold} sigma).',
            )
            return False
        return True

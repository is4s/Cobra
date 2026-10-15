import bisect
from collections import deque
from copy import deepcopy
from itertools import islice, pairwise

import numpy as np
from aspn23 import (
    AspnBase,
    MeasurementAltitude as Altitude,
    MeasurementAttitude2D as Attitude2d,
    MeasurementImu as Imu,
    MeasurementImuImuType,
    MeasurementPositionVelocityAttitude as Pva,
    TypeHeader,
    TypeTimestamp,
)
from navtk.inertial import AidingAltData, calc_force_ned, calc_rot_rate
from navtk.navutils import quat_to_dcm
from numpy.typing import NDArray
from pntos.api import (
    InertialForcesRates,
    InertialFrame,
    InertialPlugin,
    InertialSolutionRangeType,
    InertialType,
    LoggingLevel,
    Mediator,
    Message,
    StandardInertialErrors,
    StandardInertialMechanization,
)
from pntos.cobra.config import InertialConfig, config_from_registry
from pntos.cobra.utils import (
    convert_pva_to_cpp,
    linear_interp_pva,
)
from typing_extensions import override

from .inertial import Inertial

VERY_SMALL = 1e-20
MIN_NUM_DT = 10
MIN_WEIGHT = 1e-9


class ExtrasInertial(StandardInertialMechanization):
    """An inertial object which mechanizes IMU data to generate a series of inertial solutions."""

    inertial: Inertial
    mediator: Mediator
    identifier: str = 'Cobra standard inertial'

    pva_buf: deque[Pva]
    imu_buf: deque[Imu]
    reset_err_buf: deque[tuple[TypeTimestamp, StandardInertialErrors]]
    expected_dt_sec: float
    dt_sum: float
    num_dt: int
    dov: NDArray[np.float64] | None

    def __init__(
        self, config_group: str, mediator: Mediator, solution: Message
    ) -> None:
        """
        An Inertial Mechanization Object.

        Args:
            config_group (str): An :class:`pntos.cobra.config.InertialConfig` config group.
            mediator (Mediator): A :class:`pntos.api.Mediator` instance.
            solution (Message): An initial PVA message required for inertial mechanization.
        """
        self.mediator = mediator
        if not isinstance(solution.wrapped_message, Pva):
            self.mediator.log_message(
                LoggingLevel.ERROR,
                'Message must be of type Pva.',
            )
            return
        init_pva = deepcopy(solution.wrapped_message)
        init_pva.covariance = np.zeros((9, 9))

        config = config_from_registry(InertialConfig, mediator, config_group)
        if config is None:
            self.mediator.log_message(
                LoggingLevel.ERROR,
                'Unable to retrieve config from registry.',
            )
            return

        buffer_size = int(config.inertial_buffer_length / config.expected_dt + 2)
        self.imu_buf = deque(maxlen=buffer_size)
        self.pva_buf = deque(maxlen=buffer_size)
        self.reset_err_buf = deque(maxlen=buffer_size)
        self.pva_buf.append(init_pva)
        self.inertial = Inertial(init_pva)
        self.expected_dt_sec = config.expected_dt
        self.dt_sum = 0.0
        self.num_dt = 0
        self.reset_err_buf.append((init_pva.time_of_validity, self.inertial.imu_errors))
        self.imu_buf.append(
            Imu(
                TypeHeader(0, 0, 0, 0),
                init_pva.time_of_validity,
                MeasurementImuImuType.INTEGRATED,
                np.zeros(3),
                np.zeros(3),
                [],
            )
        )

        self.dov = None
        self.aiding_alt = None
        self.aiding_alt_tau = config.aiding_alt_tau

        self.process_message_types = (Imu, Attitude2d, Altitude)

    @property
    def estimated_dt(self) -> float:
        return (
            self.dt_sum / self.num_dt
            if self.num_dt > MIN_NUM_DT
            else self.expected_dt_sec
        )

    @override
    def request_solution_message_type(self) -> type[AspnBase]:
        return Pva

    @override
    def request_current_solution(self) -> Message:
        return Message(self.inertial.pva, self.identifier)

    def calc_pva(self, time: TypeTimestamp | None = None) -> Pva | None:
        if not self.pva_buf:
            return None

        if time is None:
            return self.pva_buf[-1]

        if not self.is_time_in_range(time):
            return None

        # TODO: make more robust to out of bounds
        index = bisect.bisect_left(
            self.pva_buf,
            time.elapsed_nsec,
            key=lambda pva: pva.time_of_validity.elapsed_nsec,
        )
        pva = self.pva_buf[index]
        if pva.time_of_validity.elapsed_nsec == time.elapsed_nsec:
            return pva

        return linear_interp_pva(self.pva_buf[index - 1], pva, time)

    def calc_pva_no_reset_since(
        self, time: TypeTimestamp, since: TypeTimestamp
    ) -> Pva | None:
        if (
            not self.reset_err_buf
            or self.reset_err_buf[-1][0].elapsed_nsec <= since.elapsed_nsec
            or since.elapsed_nsec >= time.elapsed_nsec
        ):
            # No resets have been performed between `since` and `time`
            return self.calc_pva(time)

        pva_since = self.calc_pva(since)
        if pva_since is None:
            return None
        imu_err_since = self.get_imu_errors(since)

        inertial_clone = Inertial(pva_since)
        inertial_clone.imu_errors = imu_err_since

        # Remechanize IMU measurements starting at `since`
        prev_pva = pva_since
        cur_pva = pva_since
        imu_index = bisect.bisect_right(
            self.imu_buf,
            since.elapsed_nsec,
            key=lambda imu: imu.time_of_validity.elapsed_nsec,
        )
        imus = iter(islice(self.imu_buf, imu_index, len(self.imu_buf)))
        # `since` might fall b/w 2 IMUs, so scale first IMU message by fraction of first IMU dt.
        first_imu = next(imus)
        scaled_imu = deepcopy(first_imu)
        scale = (
            (first_imu.time_of_validity.elapsed_nsec - since.elapsed_nsec)
            / 1e9
            / self.estimated_dt
        )
        if scale > VERY_SMALL:
            scaled_imu.meas_accel *= scale
            scaled_imu.meas_gyro *= scale
            inertial_clone.mechanize(scaled_imu)
            prev_pva = cur_pva
            cur_pva = inertial_clone.pva

        for imu in imus:
            inertial_clone.mechanize(imu)
            prev_pva = cur_pva
            cur_pva = inertial_clone.pva
            if inertial_clone.pva.time_of_validity.elapsed_nsec >= time.elapsed_nsec:
                # Only mechanize until we reach requested solution time
                break

        # Requested time either lines up exactly with current PVA or between prev_pva and cur_pva
        if time.elapsed_nsec == cur_pva.time_of_validity.elapsed_nsec:
            return cur_pva
        return linear_interp_pva(prev_pva, cur_pva, time)

    @override
    def request_solution(self, time: TypeTimestamp) -> Message | None:
        pva = self.calc_pva(time)
        return Message(pva, self.identifier)

    @override
    def request_solutions(
        self, times: list[TypeTimestamp], solution_type: InertialSolutionRangeType
    ) -> list[Message | None] | None:
        if len(times) == 0:
            return None
        solutions: list[Message | None] = []
        for time in times:
            match solution_type:
                case InertialSolutionRangeType.INERTIAL_BEST_KNOWN_SOLUTION:
                    pva = self.calc_pva(time)
                case InertialSolutionRangeType.INERTIAL_NO_UPDATES_WITHIN_RANGE:
                    pva = self.calc_pva_no_reset_since(time, times[0])
                case _:
                    self.mediator.log_message(
                        LoggingLevel.WARN,
                        f'Inertial solution type of {solution_type} is not supported.',
                    )
                    return None
            msg = Message(pva, self.identifier) if pva is not None else None
            solutions.append(msg)

        return solutions

    @override
    def is_time_in_range(self, time: TypeTimestamp) -> bool:
        start = self.request_earliest_time()
        end = self.request_latest_time()
        return start.elapsed_nsec <= time.elapsed_nsec <= end.elapsed_nsec

    @override
    def request_earliest_time(self) -> TypeTimestamp:
        return self.pva_buf[0].time_of_validity

    @override
    def request_latest_time(self) -> TypeTimestamp:
        return self.pva_buf[-1].time_of_validity

    @override
    def request_process_pntos_message_types(self) -> list[type[AspnBase]]:
        return list(self.process_message_types)

    @override
    def process_pntos_message(self, message: Message) -> None:
        if not isinstance(message.wrapped_message, self.process_message_types):
            self.mediator.log_message(
                LoggingLevel.WARN,
                f'Invalid message type received. Expected one of {self.process_message_types} but got {type(message.wrapped_message)}',
            )
            return

        if isinstance(message.wrapped_message, Attitude2d):
            # Save off deflection of vertical
            self.dov = message.wrapped_message.attitude2d
            return
        if isinstance(message.wrapped_message, Altitude):
            if self.aiding_alt_tau is None:
                # aiding alt config not enabled
                self.mediator.log_message(
                    LoggingLevel.WARN,
                    'Inertial received aiding altitude but aiding_alt_tau is not configured. Cannot process altitude measurement.',
                )
                return

            # Save off aiding alt
            if self.aiding_alt is None:
                self.mediator.log_message(
                    LoggingLevel.INFO,
                    'Beginning altitude aiding in inertial mechanization.',
                )
                self.aiding_alt = AidingAltData(
                    message.wrapped_message.altitude, 0.0, self.aiding_alt_tau
                )
            self.aiding_alt.aiding_alt = message.wrapped_message.altitude
            return

        imu = message.wrapped_message
        t = imu.time_of_validity
        dt = (t.elapsed_nsec - self.request_latest_time().elapsed_nsec) / 1e9
        est = self.estimated_dt
        # Initialization could happen at any time, so first dt may be arbitrarily small
        if self.num_dt > 0 and (dt < 0.5 * est or dt > 1.5 * est):
            self.mediator.log_message(
                LoggingLevel.WARN,
                f'Suspicious dt of {dt} compared against nominal of {est} detected at time {t.elapsed_nsec / 1e9:.9f}',
            )

        if dt > 0:
            self.dt_sum += dt
            self.num_dt += 1
            self.inertial.mechanize(imu, aiding_alt=self.aiding_alt, dov=self.dov)
            self.imu_buf.append(imu)
            self.pva_buf.append(self.inertial.pva)

    @override
    def request_forces_and_rates(
        self, time: TypeTimestamp
    ) -> InertialForcesRates | None:
        if not self.is_time_in_range(time):
            return None

        pva = self.calc_pva(time)
        if pva is None:
            return None

        index = bisect.bisect_left(
            self.imu_buf,
            time.elapsed_nsec,
            key=lambda imu: imu.time_of_validity.elapsed_nsec,
        )

        if index == len(self.imu_buf):
            return None

        imu = self.imu_buf[index]
        assert pva.quaternion is not None
        force = calc_force_ned(
            quat_to_dcm(pva.quaternion),
            self.estimated_dt,
            imu.meas_gyro,
            imu.meas_accel,
        )
        rate = calc_rot_rate(convert_pva_to_cpp(pva), self.estimated_dt, imu.meas_gyro)

        forces_and_rates = Imu(
            TypeHeader(0, 0, 0, 0),
            time,
            MeasurementImuImuType.SAMPLED,
            force,
            rate,
            [],
        )
        return InertialForcesRates(forces_and_rates, InertialFrame.INERTIAL_FRAME_NED)

    @override
    def request_average_forces_and_rates(
        self, time1: TypeTimestamp, time2: TypeTimestamp
    ) -> InertialForcesRates | None:
        if not self.is_time_in_range(time1) or not self.is_time_in_range(time2):
            return None

        start_idx = bisect.bisect_left(
            self.imu_buf,
            time1.elapsed_nsec,
            key=lambda imu: imu.time_of_validity.elapsed_nsec,
        )
        end_idx = (
            bisect.bisect_left(
                self.imu_buf,
                time2.elapsed_nsec,
                key=lambda imu: imu.time_of_validity.elapsed_nsec,
            )
            + 1
        )

        if start_idx == end_idx:
            # Nothing in range or single IMU meas
            return self.request_forces_and_rates(time2)

        imus = islice(self.imu_buf, start_idx, end_idx)
        total_weight = (time2.elapsed_nsec - time1.elapsed_nsec) / 1e9

        if total_weight < MIN_WEIGHT:
            # Avoid divide by 0
            return self.request_forces_and_rates(time1)

        out_time = TypeTimestamp(
            time1.elapsed_nsec + (time2.elapsed_nsec - time1.elapsed_nsec) // 2
        )
        summed = Imu(
            TypeHeader(0, 0, 0, 0),
            out_time,
            MeasurementImuImuType.INTEGRATED,
            np.zeros(3),
            np.zeros(3),
            [],
        )
        # Compute weighted average of forces and rates over the interval
        for imu1, imu2 in pairwise(imus):
            t1 = imu1.time_of_validity.elapsed_nsec
            t2 = imu2.time_of_validity.elapsed_nsec
            dt_ns = t2 - t1
            mid_time = TypeTimestamp(t1 + dt_ns // 2)
            f = self.request_forces_and_rates(mid_time)
            if f is None:
                return None
            weight = dt_ns / 1e9
            summed.meas_accel += f.forces_and_rates.meas_accel * weight
            summed.meas_gyro += f.forces_and_rates.meas_gyro * weight

        summed.meas_accel /= total_weight
        summed.meas_gyro /= total_weight

        return InertialForcesRates(summed, InertialFrame.INERTIAL_FRAME_NED)

    @override
    def request_reset_message_types(self) -> list[type[AspnBase]] | None:
        return [Pva]

    def reset(
        self,
        pva: Pva | None = None,
        imu_errs: StandardInertialErrors | None = None,
        imu_errs_time: TypeTimestamp | None = None,
    ) -> None:
        """Reset the internal PVA solution, inertial errors, or both.

        This method supports three modes of operation:

        1. Resetting both the solution and the inertial errors. In this case, ``pva``
           and ``imu_errs`` should be passed but ``imu_errs_time`` should be None, since
           ``pva`` includes a timestamp.
        2. Resetting just the solution. In this case only ``pva`` should be passed.
        3. Resetting just the inertial errors. In this case, ``pva`` should be None but
           both ``imu_errs`` and ``imu_errs_time`` are required.

        Note that when performing a reset ``pva`` will replace the internal solution
        and/or ``imu_errs`` will replace the inertial errors at the reset time. If
        additional solutions with later timestamps had previously been buffered by the
        plugin, re-mechanization over the interval [reset_time, latest_time] will be
        performed to compute updated solutions up to the latest time.

        Args:
            pva: PVA solution to which the plugin should reset.
            imu_errs: (StandardInertialErrors | None): An estimate of the inertial
                sensor's errors to which the plugin should reset.
            imu_errs_time (TypeTimestamp | None): The time at which ``imu_errs`` should
                be valid. This parameter should only be provided when ``pva`` is
                None; otherwise the time of validity on ``pva`` will be used.
        """
        if pva is not None and self.is_time_in_range(pva.time_of_validity):
            reset_time = pva.time_of_validity
        elif imu_errs_time is not None and self.is_time_in_range(imu_errs_time):
            reset_time = imu_errs_time
        else:
            self.mediator.log_message(
                LoggingLevel.WARN,
                'Attempted reset failed. Inputs either were None or failed in_range() check.',
            )
            return

        reset_pva = pva if pva is not None else self.calc_pva(reset_time)
        reset_err = (
            imu_errs if imu_errs is not None else self.get_imu_errors(reset_time)
        )
        # Reset the base inertial
        assert reset_pva is not None
        self.inertial.pva = reset_pva
        self.inertial.imu_errors = reset_err

        # Dump all solutions >= reset time
        pva_end_time = self.pva_buf[-1].time_of_validity
        # TODO:will imu_buf, pva_buf,and/or be aligned in time and # of elements? if so, may be able to optimize
        while pva_end_time.elapsed_nsec >= reset_time.elapsed_nsec:
            self.pva_buf.pop()
            if not self.pva_buf:
                break

            pva_end_time = self.pva_buf[-1].time_of_validity

        err_end_time = self.reset_err_buf[-1][0]
        while err_end_time.elapsed_nsec >= reset_time.elapsed_nsec:
            self.reset_err_buf.pop()
            if not self.reset_err_buf:
                break

            err_end_time = self.reset_err_buf[-1][0]

        self.pva_buf.append(reset_pva)

        # Get all imu data after reset time and re-mechanize them
        # don't use this->mechanize, as it will re-store imu data
        remech_start_idx = bisect.bisect_left(
            self.imu_buf,
            reset_time.elapsed_nsec,
            key=lambda imu: imu.time_of_validity.elapsed_nsec,
        )
        imus = islice(self.imu_buf, remech_start_idx, len(self.imu_buf))

        # If resetting to an existing record time, first imu will probably be at same
        # time. Base inertial doesn't detect a dt of zero, so need to check here.
        first_imu = next(imus)
        scale = (
            (first_imu.time_of_validity.elapsed_nsec - reset_time.elapsed_nsec)
            / 1e9
            / self.estimated_dt
        )
        if scale > VERY_SMALL:
            # integrated IMU measurements store dv and dth over a period of expected_dt.
            # We are remechanization over a fraction of expected_dt, so need to scale
            # measurements by this fraction.
            scaled_imu = deepcopy(first_imu)
            scaled_imu.meas_accel *= scale
            scaled_imu.meas_gyro *= scale
            self.inertial.mechanize(scaled_imu)
            self.pva_buf.append(self.inertial.pva)
        # Re-mechanize the rest of the IMU measurements
        for imu in imus:
            self.inertial.mechanize(imu)
            self.pva_buf.append(self.inertial.pva)

        self.reset_err_buf.append((reset_time, reset_err))

    @override
    def reset_solution(self, message: Message) -> None:
        if not isinstance(message.wrapped_message, Pva):
            self.mediator.log_message(
                LoggingLevel.ERROR,
                'Message must be of type Pva.',
            )
            return

        self.reset(pva=message.wrapped_message)

    @override
    def correct_sensor_errors(
        self, time: TypeTimestamp, errors: StandardInertialErrors
    ) -> None:
        self.reset(imu_errs=errors, imu_errs_time=time)

    def get_imu_errors(self, time: TypeTimestamp) -> StandardInertialErrors:
        index = bisect.bisect_left(
            self.reset_err_buf,
            time.elapsed_nsec,
            key=lambda time_and_error: time_and_error[0].elapsed_nsec,
        )
        if index < len(self.reset_err_buf):
            return self.reset_err_buf[index][-1]

        return self.inertial.imu_errors

    @override
    def request_sensor_errors(
        self, time: TypeTimestamp
    ) -> StandardInertialErrors | None:
        return self.get_imu_errors(time)


class ExtrasInertialPlugin(InertialPlugin):
    """An inertial plugin that generates instances of the :class:`internal.ExtrasInertial` class.

    This inertial differs from the :class:pntos.cobra.StandardInertialPlugin in a few ways:

    1. The mechanization is implemented in python instead of in NavToolkit (C++)
    2. This mechanization supports altitude aiding
    3. This mechanization supports deflection of vertical (DoV) corrections
    4. This mechanization integrates attitude via quaternion integration instead of DCM
        integration for improved accuracy, since quat <--> DCM conversion can result in a slight loss of precision.
    """

    mediator: Mediator | None

    def __init__(self, identifier: str) -> None:
        """
        An Inertial Plugin.

        Args:
            identifier (str): The plugin identifier passed to the
                :meth:`pntos.api.CommonPlugin.identifier` field.
        """
        self.identifier = identifier

    @override
    def init_plugin(
        self,
        plugin_resources_location: str | None = None,
        mediator: Mediator | None = None,
    ) -> None:
        if mediator is not None:
            self.mediator = mediator
        else:
            self.mediator = None
            print('Error: mediator cannot be None.')

    @override
    def shutdown_plugin(self) -> None:
        pass

    @override
    def is_inertial_type_supported(self, inertial_type: type[InertialType]) -> bool:
        return issubclass(inertial_type, StandardInertialMechanization)

    @override
    def new_inertial(
        self,
        inertial_type: type[InertialType],
        solution: Message,
        config_group: str | None = None,
    ) -> InertialType | None:
        if self.mediator is None:
            print(
                'Error: mediator is None. '
                + 'StandardInertialPlugin.init_plugin '
                + 'must be called and passed a valid mediator '
                + 'before new_preprocessor.'
            )
            return None
        if config_group is None:
            self.mediator.log_message(
                LoggingLevel.ERROR,
                'config_group is a required parameter for this plugin and cannot be None.',
            )
            return None
        if self.is_inertial_type_supported(inertial_type):
            return ExtrasInertial(config_group, self.mediator, solution)
        self.mediator.log_message(LoggingLevel.ERROR, 'Unsupported type requested.')
        return None

from math import cos, sin, sqrt

import numpy as np
from aspn23 import (
    MeasurementImu as IMU,
    MeasurementPositionVelocityAttitude as Pva,
    MeasurementPositionVelocityAttitudeErrorModel as PvaErrorModel,
    TypeTimestamp,
)
from navtk.inertial import (
    AidingAltData,
    apply_aiding_alt_accel,
    calc_force_and_acceleration_offset,
    calc_force_ned,
    calc_rot_rate,
)
from navtk.navutils import (
    ROTATION_RATE,
    calculate_gravity_schwartz,
    meridian_radius,
    quat_norm,
    quat_prop,
    quat_to_dcm,
    transverse_radius,
)
from numpy import float64
from numpy.typing import NDArray
from pntos.api import StandardInertialErrors


def integrate_position(
    dt_sec: float,
    v_ned0: NDArray[float64],
    v_ned1: NDArray[float64],
) -> NDArray[float64]:
    """Calculate the NED frame change in position from NED frame velocity.

    Note that the integration method used is trapezoidal integration, where:

        delta_pos = 0.5 * (v0 + v1) * dt

    Args:
        dt_sec: Delta time to integrate over (sec)
        v_ned0: NED frame velocity at the start of mechanization, m/s.
        v_ned1: NED frame velocity at the end of the mechanization period (result of integrating accelerations starting from v_ned0), m/s.

    Returns:
        3-D delta position array in the NED frame (m)
    """
    return (v_ned1 + v_ned0) / 2 * dt_sec


def calc_acceleration(
    C_s_to_ned0: NDArray[float64],
    r_e: float,
    r_n: float,
    alt0: float,
    cos_l: float,
    dt: float,
    dth: NDArray[float64],
    dv: NDArray[float64],
    g: NDArray[float64],
    sec_l: float,
    sin_l: float,
    v_ned0: NDArray[float64],
) -> NDArray[float64]:
    """Calculates acceleration from imu measurements and location-based parameters.

    Args:
        C_s_to_ned0: The inertial's current sensor-to-NED DCM.
        r_e: Transverse radius of earth (meters)
        r_n: Meridian radius of earth (meters)
        alt0: The inertial's current ellipsoidal altitude (meters).
        cos_l: Cosine of inertial latitude.
        dt: Delta time that acceleration is to be integrated over (sec).
        dth: 3-element array of measured delta rotations over dt in the inertial sensor frame, rad.
        dv: 3-element array of measured delta velocities over dt in the inertial sensor frame, m/s.
        g: Estimated local gravity along North, East and Down axes, m/s^2.
        sec_l: Secant of inertial latitude.
        sin_l: Sine of inertial latitude.
        v_ned0: 3-element array of inertial velocity in the NED frame, m/s.

    Returns:
        The computed 3-D acceleration in the NED frame (m/s^2)
    """
    f_ned = calc_force_ned(C_s_to_ned0, dt, dth, dv)

    offset = calc_force_and_acceleration_offset(
        r_e, r_n, alt0, cos_l, g, sec_l, sin_l, v_ned0
    )
    return f_ned + offset


class Inertial:
    """Inertial mechanization class.

    Provides a standard NED inertial mechanization capability with stored state and the
    ability to reset the position, velocity and attitude data in various formats or
    applying measurement error corrections.

    The mechanization algorithm is obtained from 'Strapdown Inertial Navigation
    Technology, 2nd Edition' by D.H. Titterton and J.L. Weston.
    """

    _pva: Pva
    _imu_errors: StandardInertialErrors

    def __init__(self, init_pva: Pva) -> None:
        """Constructor.

        Args:
            init_pva (MeasurementPositionVelocityAttitude): Initial PVA solution from which to start mechanizing.
        """
        self._pva = init_pva
        self._imu_errors = StandardInertialErrors(
            accel_biases=np.zeros(3),
            gyro_biases=np.zeros(3),
            accel_scale_factors=np.zeros(3),
            gyro_scale_factors=np.zeros(3),
        )

    @property
    def pva(self) -> Pva:
        """Get the current PVA solution."""
        return self._pva

    @pva.setter
    def pva(self, pva: Pva) -> None:
        """Set the current PVA solution to the provided PVA."""
        self._pva = pva

    @property
    def imu_errors(self) -> StandardInertialErrors:
        """Get the current IMU errors."""
        return self._imu_errors

    @imu_errors.setter
    def imu_errors(self, imu_errors: StandardInertialErrors) -> None:
        """Set the current IMU errors to the provided errors."""
        self._imu_errors = imu_errors

    def apply_error_model(
        self, dt: float, dv: NDArray[float64], dth: NDArray[float64]
    ) -> tuple[NDArray[float64], NDArray[float64]]:
        """Use the currently-stored IMU errors to correct an IMU measurement.

        Args:
            dt (float): Delta time over which the measurement was taken (seconds).
            dv (NDArray[float64]): 3-D delta-velocity in the platform frame (m/s)
            dth (NDArray[float64]): 3-D delta-rotation in the platform frame (rad)

        Returns:
            tuple[NDArray[float64], NDArray[float64]]: Corrected dv and dth measurements.
        """
        corrected_dv = self._imu_errors.accel_biases * -dt + dv / (
            1.0 + self._imu_errors.accel_scale_factors
        )
        corrected_dth = self._imu_errors.gyro_biases * -dt + dth / (
            1.0 + self._imu_errors.gyro_scale_factors
        )
        return corrected_dv, corrected_dth

    def mechanize(
        self,
        imu: IMU,
        aiding_alt: AidingAltData | None = None,
        dov: NDArray[float64] | None = None,
    ) -> None:
        """Perform a single mechanization step.

        Integrates 3-D delta-velocity and delta-theta measurements to obtain a new PVA
        solution at the current IMU measurement time.

        Args:
            imu: The IMU measurement to process
            aiding_alt: Optional altitude aiding data used to constrain the vertical drift of the integrated solution.
            dov: Optional 2x1 deflection-of-vertical vector providing the rotational offset of gravity at the current position in the north and east directions.
        """
        dt_sec = (
            imu.time_of_validity.elapsed_nsec - self._pva.time_of_validity.elapsed_nsec
        ) * 1e-9
        dv = imu.meas_accel
        dth = imu.meas_gyro
        dv, dth = self.apply_error_model(dt_sec, dv, dth)

        llh0 = np.array([self._pva.p1, self._pva.p2, self._pva.p3])
        v_ned0 = np.array([self._pva.v1, self._pva.v2, self._pva.v3])
        quat0 = self._pva.quaternion
        assert quat0 is not None
        C_s_to_ned0 = quat_to_dcm(quat0)

        lat0 = llh0[0]
        lon0 = llh0[1]
        alt0 = llh0[2]

        sin_l = sin(lat0)
        cos_l = cos(lat0)
        sec_l = 1 / cos_l
        tan_l = sin_l / cos_l

        # Take into account earth is elliptical ... Equation 3.82, pg 54, Titterton text
        r_n = meridian_radius(lat0)
        r_e = transverse_radius(lat0)

        r_zero = sqrt(r_n * r_e)

        g = calculate_gravity_schwartz(alt0, lat0)

        if dov is not None:
            dov_n, dov_e = dov
            dov_dcm = np.array(
                [
                    [cos(dov_n), 0, -sin(dov_n)],
                    [0, cos(dov_e), -sin(dov_e)],
                    [sin(dov_n), sin(dov_e), cos(dov_n + dov_e)],
                ],
            )
            g = dov_dcm @ g

        # Propagate attitude forward. Note that it's more efficient and numerically
        # stable to propagate quaternion directly than to convert to DCM, propagate the
        # DCM, and convert back to quaternion. TODO: would maybe be even better to
        # calculate rotation rate from quat0 instead of C_s_to_ned0.
        rot_rate = calc_rot_rate(
            C_s_to_ned0,
            r_e,
            r_n,
            alt0,
            cos_l,
            dt_sec,
            dth,
            sin_l,
            tan_l,
            v_ned0,
            ROTATION_RATE,
        )
        rot_vec = rot_rate * dt_sec
        quat1 = quat_norm(quat_prop(quat0, rot_vec))

        # Calculate rates of change of Lat and Long... Equation 3.82, pg 54, Titterton text
        accel_ned = calc_acceleration(
            C_s_to_ned0,
            r_e,
            r_n,
            alt0,
            cos_l,
            dt_sec,
            dth,
            dv,
            g,
            sec_l,
            sin_l,
            v_ned0,
        )

        # Apply aiding altitude
        c1 = 0.0
        if aiding_alt is not None:
            c1 = apply_aiding_alt_accel(r_zero, accel_ned, aiding_alt, alt0, dt_sec, g)

        # Integrate once to get the velocities
        v_ned1 = v_ned0 + accel_ned * dt_sec

        # Integrate again to get position
        delta_pos_ned = integrate_position(dt_sec, v_ned0, v_ned1)

        # Adjust the vertical channel position by adding the aiding factor.
        if aiding_alt is not None:
            delta_pos_ned[2] += c1 * (alt0 - aiding_alt.aiding_alt) * dt_sec

        # Update latitude
        lat1 = lat0 + delta_pos_ned[0] / (r_n + alt0)
        # Update longitude
        lon1 = lon0 + delta_pos_ned[1] * sec_l / (r_e + alt0)
        # Update height
        alt1 = alt0 - delta_pos_ned[2]

        new_time = TypeTimestamp(
            self._pva.time_of_validity.elapsed_nsec + int(dt_sec * 1e9)
        )
        self._pva = Pva(
            self._pva.header,
            new_time,
            self._pva.reference_frame,
            lat1,
            lon1,
            alt1,
            v_ned1[0],
            v_ned1[1],
            v_ned1[2],
            quat1,
            np.zeros((9, 9)),
            PvaErrorModel.NONE,
            np.array([]),
            [],
        )

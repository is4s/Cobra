from dataclasses import dataclass

from .BaseConfig import BaseConfig


@dataclass
class InertialConfig(BaseConfig):
    group: str

    """
    Configuration for the inertial mechanization and buffering.
    """

    expected_dt: float
    """
    The expected delta-time between inertial messages, in seconds.
    """

    inertial_buffer_length: float
    """
    The length of the inertial buffer in seconds.
    """

    channels: tuple[str, ...]
    """
    Channel(s) containing inertial measurements to process.

    At a minimum, this should include an IMU channel to process. Depending on the inertial plugin being used, potential additional channels include:
    * MeasurementAttitude2d messages containing deflection of vertical measurements about the NE plane.
    * MeasurementAltitude messages containing aiding altitude measurements.
    """

    C_imu_to_platform: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    """DCM used to rotate measurements from IMU sensor frame to platform frame."""

    aiding_alt_tau: float | None = None
    """The value of lambda, time constant of the control loop (seconds), to use when
    calculating coefficients for altitude aiding. If None, no altitude aiding will be
    performed.

    NOTE: It is not recommended to enable altitude aiding if inertial feedback is
    enabled, especially if the altitude inertial error state is being updated with other
    measurements."""

from copy import copy
from typing import cast

import numpy as np
from aspn23 import (
    MeasurementPositionVelocityAttitude,
    MeasurementPositionVelocityAttitudeErrorModel,
    TypeTimestamp,
)
from navtk.navutils import quat_norm


def linear_interp_pva(
    pva1: MeasurementPositionVelocityAttitude,
    pva2: MeasurementPositionVelocityAttitude,
    time: TypeTimestamp,
) -> MeasurementPositionVelocityAttitude:
    """Linear interpolate between two PVAs.

    Args:
        pva1 (MeasurementPositionVelocityAttitude): First PVA
        pva2 (MeasurementPositionVelocityAttitude): Second PVA
        time (TypeTimestamp): Time at which to compute interpolated PVA. Assumed to be within pva1.time_of_validity and pva2.time_of_validity.

    Returns:
        MeasurementPositionVelocityAttitude: The interpolated PVA. Note that only the PVA itself will be interpolated, not the covariance. pva2.covariance will be used for the returned covariance.
    """
    t1_ns = pva1.time_of_validity.elapsed_nsec
    t2_ns = pva2.time_of_validity.elapsed_nsec
    t_mid_ns = time.elapsed_nsec
    frac = (t_mid_ns - t1_ns) / (t2_ns - t1_ns)

    # Simple linear interpolation for pos and vel
    posvel1 = np.array([pva1.p1, pva1.p2, pva1.p3, pva1.v1, pva1.v2, pva1.v3])
    posvel2 = np.array([pva2.p1, pva2.p2, pva2.p3, pva2.v1, pva2.v2, pva2.v3])
    posvel_mid = posvel1 + frac * (posvel2 - posvel1)

    # Spherical linear interpolation for attitude
    q1 = cast(np.ndarray, pva1.quaternion)
    q2 = cast(np.ndarray, pva2.quaternion)
    d = q1 @ q2
    if d < 0:
        q2 = -q2
        d = -d

    if d > 0.999:  # noqa: PLR2004
        # If small delta b/w quaternions, fallback to normalized linear interpolation
        q_mid = quat_norm(q1 + frac * (q2 - q1))
    else:
        theta0 = np.arccos(d)
        theta_frac = theta0 * frac
        sin_theta0 = np.sin(theta0)
        sin_theta_frac = np.sin(theta_frac)
        s0 = np.sin(theta0 - theta_frac) / sin_theta0
        s1 = sin_theta_frac / sin_theta0
        q_mid = s0 * q1 + s1 * q1

    return MeasurementPositionVelocityAttitude(
        copy(pva2.header),
        TypeTimestamp(t_mid_ns),
        pva2.reference_frame,
        posvel_mid[0],
        posvel_mid[1],
        posvel_mid[2],
        posvel_mid[3],
        posvel_mid[4],
        posvel_mid[5],
        q_mid,
        pva2.covariance,
        MeasurementPositionVelocityAttitudeErrorModel.NONE,
        np.array([]),
        [],
    )

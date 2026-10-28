import numpy as np
from navtk.filtering import NavSolution
from navtk.navutils import east_to_delta_lon, north_to_delta_lat
from numpy import float64


def nav_solution_to_platform_origin(
    solution: NavSolution, lever_arm: tuple[float, float, float] | None
) -> None:
    """
    A utility function that adjusts a navigational solution by the additive inverse of a lever arm
    in the platform frame. If input parameter requirements are properly met, `solution` will be at
    the platform origin after this is called.
    Note that this function only shifts position and expects zero velocity and should only be used
    for static alignment algorithms.
    Args:
        solution (NavSolution): A navigational solution originating at a sensor.
        lever_arm (tuple[float, float, float]): The 3-D vector representing the adjustment
        from the platform frame to the sensor frame, in the platform frame.
    """
    if lever_arm is None:
        return
    ned_arm = solution.rot_mat.T @ lever_arm
    new_lat = solution.pos[0] - north_to_delta_lat(
        ned_arm[0],
        solution.pos[0],
        solution.pos[2],
    )
    new_long = solution.pos[1] - east_to_delta_lon(
        ned_arm[1], solution.pos[0], solution.pos[2]
    )
    new_height = solution.pos[2] + ned_arm[2]
    solution.pos = np.array([new_lat, new_long, new_height], dtype=float64)
    return

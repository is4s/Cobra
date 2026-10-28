import shutil
from pathlib import Path
from subprocess import Popen

from pntos.api import LoggingLevel

from .apps import kill, monitor_app_output, run_app, wait_until_file_stable


def get_ros_bag_file(specified_file: Path) -> Path:  # pragma: no cover
    actual_file = specified_file / f'{specified_file}_0.db3'
    if not actual_file.exists():
        actual_file = specified_file / f'{specified_file}_0.mcap'

    return actual_file


def run_ros_logger(output_file: Path) -> Popen[bytes]:  # pragma: no cover
    # Remove any pre-existing output
    if Path(output_file).exists():
        shutil.rmtree(output_file)
    return Popen(
        ['ros2', 'bag', 'record', '-a', '-s', 'mcap', '-o', output_file],
        start_new_session=True,
    )


def run_ros_bag_player(logfile: Path) -> Popen[bytes]:  # pragma: no cover
    return Popen(
        # Rate must be slow enough for fastest topics to be published
        # at full speed in the CI. See "Using ROS" docs.
        ['ros2', 'bag', 'play', '-r', '10', '--log-level', 'warn', logfile],
        start_new_session=True,
    )


def run_pntos_with_ros_transport(
    app: Path,
    input_log: Path,
    output_log: Path,
    validate: LoggingLevel | None = None,
) -> int:  # pragma: no cover
    """Spin up app and network tools necessary to run it, process log, then shut down.

    Args:
        app (pathlib.Path): Path to app to run.
        input_log (pathlib.Path): ROS log containing the measurements to be processed.
        output_log (pathlib.Path): ROS log to which output should be recorded.
        validate (LoggingLevel | None): Whether to validate the app's output. `LoggingLevel.ERROR`
            ensures no errors,`LoggingLevel.WARN` ensures no errors or warnings, and `None`
            disables validation. Defaults to `None`.

    Returns:
        Return code of app. Will be 0 if app ran and terminated successfully.
    """
    # initialize process variables to avoid possibly unbound errors
    logplayer_process = None
    logger_process = None
    app_process = None

    try:
        logger_process = run_ros_logger(output_log)
        app_process = run_app(app, validate=validate)

        # Wait for all plugins to start up
        done_msg = 'Ctrl + C'
        assert app_process.stdout is not None
        monitor_app_output(app_process.stdout, validate=validate, wait_for_msg=done_msg)

        # Now just monitor app output asynchronously
        monitor_app_output(app_process.stdout, validate=validate, separate_thread=True)

        # play log
        logplayer_process = run_ros_bag_player(input_log)

        actual_output_log = get_ros_bag_file(output_log)
        wait_until_file_stable(actual_output_log)

    finally:
        if app_process is not None:  # ty: ignore[redundant-condition-strict]
            kill(app_process)
        if logger_process is not None:  # ty: ignore[redundant-condition-strict]
            kill(logger_process)
        if logplayer_process is not None:  # ty: ignore[redundant-condition-strict]
            kill(logplayer_process)

    return app_process.returncode if app_process else -1

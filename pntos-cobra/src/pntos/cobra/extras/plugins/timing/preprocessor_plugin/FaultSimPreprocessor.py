from aspn23 import MeasurementTime
from pntos.api import LoggingLevel, Mediator, Message, Preprocessor
from pntos.cobra.extras.config import FaultConfig, FaultType
from typing_extensions import override

BILLION = int(1e9)


# Add some attosecs to time in (ns, as) with rollover
def add_attosec(curr_ns: int, curr_as: int, as_to_add: int) -> tuple[int, int]:
    curr_as += as_to_add

    if curr_as >= BILLION:
        curr_ns += curr_as // BILLION
        curr_as = curr_as % BILLION
    elif curr_as < 0:
        curr_ns += (curr_as // BILLION) - 1
        curr_as = curr_as % BILLION

    return curr_ns, curr_as


class Fault:
    config: FaultConfig
    active: bool

    def __init__(self, config: FaultConfig) -> None:
        self.config = config
        self.active = False

    def apply_fault(self, message: MeasurementTime) -> bool:
        match self.config.fault_type:
            case FaultType.OUTAGE:
                # On outage: drop message
                return False
            case FaultType.JUMP:
                # On jump: modify time meas by jump_amt
                (
                    message.elapsed_nsec[0],
                    message.elapsed_attosec[0],
                ) = add_attosec(
                    message.elapsed_nsec[0],
                    message.elapsed_attosec[0],
                    int(self.config.fault_value or 0),
                )
            case FaultType.RAMP:
                # On ramp: modify time meas by ramp_slope per sec elapsed since fault start
                meas_ns = message.elapsed_nsec[0]
                meas_as = message.elapsed_attosec[0]
                # TODO: fix
                sec_since_start = (meas_ns - self.config.start_time) / 1e9
                ramp_as = int(sec_since_start * self.config.fault_value)
                meas_ns, meas_as = add_attosec(meas_ns, meas_as, ramp_as)

        return True

    def update_status(self, time: float, mediator: Mediator) -> None:
        """
        Print status update if needed.

        - time: Current relative time in nanoseconds.
        - mediator: Mediator object for logging messages.
        """
        fault_active = self.config.start_time <= time <= self.config.end_time

        if fault_active and not self.active:
            mediator.log_message(
                LoggingLevel.INFO,
                f"Beginning fault of type '{self.config.fault_type}' from time {self.config.start_time / 1e9:.2f}s to {self.config.end_time / 1e9:.2f}s (cur_time={time / 1e9:.2f}s).",
            )
            self.active = True
        elif not fault_active and self.active:
            mediator.log_message(
                LoggingLevel.INFO,
                f"Fault of type '{self.config.fault_type}' has ended at time {time / 1e9:.2f}.",
            )
            self.active = False


class FaultSimPreprocessor(Preprocessor):
    def __init__(
        self, mediator: Mediator, faults: tuple[FaultConfig, ...] | None
    ) -> None:
        self.mediator = mediator
        self.faults = [Fault(f) for f in faults] if faults is not None else []
        self.first_msg_time: int | None = None

    @override
    def process_pntos_message(self, message: Message) -> list[Message] | None:
        aspn_msg = message.wrapped_message
        if not isinstance(aspn_msg, MeasurementTime):
            self.mediator.log_message(
                LoggingLevel.WARN,
                f"FaultSimulation preprocessor expected measurement of type 'MeasurementTime', but got measurement of type {type(aspn_msg)}. Cannot simulate faults.",
            )
            return None

        cur_ns = aspn_msg.time_of_validity.elapsed_nsec

        # Only ns-level precision needed
        if self.first_msg_time is None:
            self.first_msg_time = cur_ns

        # Time (ns) since 1st message
        rel_time = cur_ns - self.first_msg_time

        # Pass through each fault
        keep_msg = True
        for fault in self.faults:
            fault.update_status(rel_time, self.mediator)

            if fault.active:
                keep_msg = fault.apply_fault(aspn_msg)

        if keep_msg:
            return [message]

        return []

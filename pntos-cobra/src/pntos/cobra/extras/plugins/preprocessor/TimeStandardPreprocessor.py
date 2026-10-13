"""
TimeStandardPreprocessor.

A preprocessor that takes in messages with different time standards (aka clock
identifiers) and converts them to TAI (if possible).
"""

from aspn23 import MeasurementTime
from pntos.api import Message, Preprocessor
from typing_extensions import override

BILLION = 1000000000
LEAP_SECONDS_SINCE_1970 = 27
TAI_MINUS_UTC = (LEAP_SECONDS_SINCE_1970 + 10) * BILLION  # ns
TAI_MINUS_GPST = 315964809 * BILLION  # ns
TAI_MINUS_GAL = 935280009 * BILLION  # ns
UTC_MINUS_GLO = 315964800 * BILLION  # ns
TAI_MINUS_BEI = 1136073623 * BILLION  # ns


class TimeStandardPreprocessor(Preprocessor):
    @override
    def process_pntos_message(self, message: Message) -> list[Message] | None:
        aspn_msg = message.wrapped_message
        if isinstance(aspn_msg, MeasurementTime):
            times = aspn_msg.elapsed_nsec
            ids = aspn_msg.clock_id

            for idx in range(len(times)):
                match ids[idx]:
                    case 2:
                        # UTC. Add in leap second correction TODO: this is not
                        # a constant offset since leap seconds change.
                        times[idx] += TAI_MINUS_UTC
                        ids[idx] = 1
                    case 3:
                        # GPS System Time. Since GPST uses 6 Jan 1980 epoch and
                        # TAI uses 1 Jan 1970, just add constant correction.
                        times[idx] += TAI_MINUS_GPST
                        ids[idx] = 1
                    case 4:
                        # Galileo System Time. Since Galileo uses 21 Aug 1980
                        # epoch and TAI uses 1 Jan 1970, just add constant
                        # correction.
                        times[idx] += TAI_MINUS_GAL
                        ids[idx] = 1
                    case 5:
                        # GLONASS System Time. GLONASS uses 6 Jan 1980
                        # epoch and has leap second adjustments like UTC.
                        times[idx] += UTC_MINUS_GLO + TAI_MINUS_UTC
                        ids[idx] = 1
                    case 6:
                        # Beidou System Time. Since Beidou uses 1 Jan 2006
                        # epoch and TAI uses 1 Jan 1970, just add constant
                        # correction.
                        times[idx] += TAI_MINUS_BEI
                        ids[idx] = 1

                    # For case 0 (ASPN System time), leave unchanged because
                    # there is not a known offset between this and TAI. For
                    # case 1 (TAI), no change necessary. For all other cases
                    # (7+), leave unchanged as time standard is unknown.

        return [message]

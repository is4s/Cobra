from dataclasses import dataclass, field

from .BaseConfig import BaseConfig


@dataclass
class LcmTransportConfig(BaseConfig):
    """Configuration for LcmTransportPlugin.

    Attributes:
        group (str): Inherited from BaseConfig. The registry group in which to store this config.
        url (str): LCM URL to which the transport should connect. Will subscribe and publish to this address.
        subscribe_to (str): A regex string indicating which channels to which the transport should subscribe.
    """

    group: str = field(default='config/lcm_transport', kw_only=True, init=True)
    url: str = 'tcpq://'
    subscribe_to: str = '^((?!pntos).)*$'


@dataclass(kw_only=True)
class LcmLogTransportConfig(BaseConfig):
    """
    Configuration for LcmLogTransportPlugin, which processes messages from an LCM log.
    """

    group: str = field(default='config/lcm_log_transport', kw_only=True, init=True)

    input_file: str | None = None
    """
    Optional path of an LCM log to be processed.
    """

    output_file: str | None = None
    """
    Optional path of the LCM log to which the transport should record messages.

    NOTE: If output_file already exists, it will be overwritten. Thus, it must be different from input_file.
    """

    channels_to_process: tuple[str, ...] | None = None
    """
    List of channels to process. If None, will process all channels.

    NOTE: This only selects the channels to pass to the Mediator for processing,
    it does not control which channels are recorded to the output log
    (see :attr:`record_input_channels` and :attr:`channels_not_to_record`).
    """

    record_input_channels: bool = True
    """
    Flag to control whether input channels are written to the output log.

    Defaults to `True`. When enabled, the output log will contain all channels from input log, excluding those in :attr:`channels_not_to_record`.
    This is useful if there are channels in the input log that do not need to be processed in the filter (e.g. a truth channel)
    """

    channels_not_to_record: tuple[str, ...] | None = None
    """
    If :attr:`record_input_channels` is `True`, list of channels in input log to avoid recording.

    An example of a channel in the input log to exclude would be a live filter solution,
    since this could conflict with the postprocessed solution that gets recorded to the output log.
    """

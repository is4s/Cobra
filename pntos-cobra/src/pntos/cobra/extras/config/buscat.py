from dataclasses import dataclass, field

from pntos.cobra.config import BaseConfig

CONTROLLER_BUFFER_LENGTH_SEC = 2.0


@dataclass
class BuscatConfig(BaseConfig):
    """Config for BuscatControllerPlugin.

    Attributes:
        group (str): Inherited from BaseConfig. Registry group in which to store this config.
        output_transports (tuple[str, ...]): Identifiers of transport plugins through which to route output messages.
        output_channel_prefix (str): Optional prefix to prepend to channel names before passing them out through output transports.
        auto_shutdown (bool): If True, will automatically shut down once 'ready_to_shutdown'
            flag in 'controller/flags' group is set. Otherwise, will simply log a message
            informing the user the app is ready to shut down.
    """

    # INHERITED FIELDS
    group: str = field(default='config/buscat', init=False)

    # UNIQUE FIELDS
    output_transports: tuple[str, ...] | None = None
    """Identifiers of transport plugins through which to route output messages."""

    output_channel_prefix: str = ''

    auto_shutdown: bool = True

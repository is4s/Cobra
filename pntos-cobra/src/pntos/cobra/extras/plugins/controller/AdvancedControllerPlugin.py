from pntos.api import ControllerPlugin, LoggingLevel, Mediator, PreprocessorPlugin
from pntos.cobra import StandardControllerPlugin
from pntos.cobra.config import config_from_registry
from pntos.cobra.extras.config import AdvancedControllerConfig
from pntos.cobra.extras.utils import PreprocessorManager
from pntos.cobra.internal import StandardMediator
from pntos.cobra.utils import find_base_plugin_type
from typing_extensions import override

from .AdvancedMediator import AdvancedMediator


class AdvancedControllerPlugin(StandardControllerPlugin):
    """
    This controller plugin adds preprocessing to pntos.cobra.StandardControllerPlugin.

    Other than the supporting a set of preprocessors through which messages can be fed
    prior to being buffered, this plugin is identical to the standard Cobra controller.
    """

    @override
    def _create_mediators(self) -> list[Mediator]:
        return [
            AdvancedMediator(p.identifier, find_base_plugin_type(p))
            for p in self._plugins
        ]

    @override
    def _extract_config(self) -> None:
        temp_mediator = AdvancedMediator(self.identifier, ControllerPlugin)
        config = config_from_registry(
            AdvancedControllerConfig,
            temp_mediator,
            AdvancedControllerConfig.group,
        )
        if config is None:
            self._log(
                LoggingLevel.ERROR,
                f'Could not extract AdvancedControllerConfig from group {AdvancedControllerConfig.group}. Cannot initialize controller plugin.',
            )
            return

        with temp_mediator.registry.batch_start('controller/flags') as kvs:
            kvs.request_notify('ready_to_shutdown', self._ready_to_shutdown_callback)

        StandardMediator._buffer_time_nsec = int(config.buffer_length_sec * 1e9)
        if config.publish_interval is not None:
            StandardMediator._publish_interval_ns = int(config.publish_interval * 1e9)

        self._auto_shutdown = config.auto_shutdown

        if config.preprocessors is not None:
            preprocessor_plugins = [
                p for p in self._plugins if isinstance(p, PreprocessorPlugin)
            ]
            AdvancedMediator._preprocessor_manager = PreprocessorManager(
                preprocessor_plugins, config.preprocessors, temp_mediator
            )

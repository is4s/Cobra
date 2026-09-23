from pntos.api import LoggingLevel, Mediator, Preprocessor, PreprocessorPlugin
from pntos.cobra.config import config_from_registry
from pntos.cobra.extras.config import (
    FaultSimulatorPreprocessorConfig,
    TimeStandardPreprocessorConfig,
)
from typing_extensions import override

from .FaultSimPreprocessor import FaultSimPreprocessor
from .TimeStandardPreprocessor import TimeStandardPreprocessor


class TimePreprocessorPlugin(PreprocessorPlugin):
    def __init__(self, identifier: str) -> None:
        self.mediator = None
        self.identifier = identifier
        self.preprocessor_identifiers = [
            FaultSimulatorPreprocessorConfig.identifier,
            TimeStandardPreprocessorConfig.identifier,
        ]

    @override
    def init_plugin(
        self,
        plugin_resources_location: str | None = None,
        mediator: Mediator | None = None,
    ) -> None:
        if mediator is None:
            print('The mediator input parameter cannot be null.')
            return
        self.mediator = mediator

    @override
    def shutdown_plugin(self) -> None:
        pass

    @override
    def new_preprocessor(
        self, preprocessor_index: int, config_group: str | None = None
    ) -> Preprocessor | None:
        assert self.mediator is not None

        match preprocessor_index:
            case 0:
                assert config_group is not None

                config = config_from_registry(
                    FaultSimulatorPreprocessorConfig, self.mediator, config_group
                )
                if config and config.enabled:
                    return FaultSimPreprocessor(self.mediator, config.faults)

                return None
            case 1:
                return TimeStandardPreprocessor()
            case _:
                self.mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Preprocessor index {preprocessor_index} does not exist in TimePreprocessorPlugin.',
                )
                return None

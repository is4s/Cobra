"""
AdvancedStateModelingPlugin.

Provides the AdvancedStateModelProvider for the timing filter.
"""

from pntos.api import (
    Mediator,
    StandardStateModelProvider,
    StateModelingPlugin,
    StateModelProviderType,
)
from typing_extensions import override

from .AdvancedStateModelProvider import AdvancedStateModelProvider


class AdvancedStateModelingPlugin(StateModelingPlugin):
    """A Clock Sensor Plugin providing a AdvancedStateModelProvider."""

    def __init__(self, identifier: str) -> None:
        self.identifier = identifier
        self.mediator = None

    @override
    def init_plugin(
        self,
        plugin_resources_location: str | None = None,
        mediator: Mediator | None = None,
    ) -> None:
        if mediator is not None:
            self._mediator = mediator

    @override
    def shutdown_plugin(self) -> None:
        pass

    @override
    def is_fusion_type_supported(
        self, fusion_type: type[StateModelProviderType]
    ) -> bool:
        return fusion_type is StandardStateModelProvider

    @override
    def new_state_model_provider(
        self, fusion_type: type[StateModelProviderType]
    ) -> StateModelProviderType | None:
        if not self.is_fusion_type_supported(fusion_type):
            return None

        return AdvancedStateModelProvider(self._mediator)

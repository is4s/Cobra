"""
ClockStateModelProvider.

Holds the ClockBiasStateBlock and the TimeMeasurementProcessor.
"""

from pntos.api import (
    LoggingLevel,
    Mediator,
    StandardFusionEngine,
    StandardMeasurementProcessor,
    StandardStateModelProvider,
    VirtualStateBlock,
)
from pntos.cobra.config import config_from_registry
from pntos.cobra.extras.config import TimingInputConfig
from typing_extensions import override

from .TimeMeasurementProcessor import TimeMeasurementProcessor


class ClockStateModelProvider(StandardStateModelProvider):
    def __init__(self, mediator: Mediator) -> None:
        self.identifier = 'Clock State Model Provider'
        self._mediator = mediator
        self.processor_identifiers: list[str] = ['time']
        self.block_identifiers: list[str] = []
        self.virtual_block_identifiers: list[str] = []

    @override
    def new_processor(
        self,
        processor_index: int,
        engine: StandardFusionEngine | None,
        label: str,
        state_block_labels: list[str],
        config_group: str | None,
    ) -> StandardMeasurementProcessor | None:
        """
        Generate a new StandardMeasurementProcessor that describes the relationship between a measurement and a set of states.

        Args:
            processor_index (int): Index into self.processor_identifiers used to select the desired type of measurement processor.

                - Index 0 corresponds to a :class:`TimeMeasurementProcessor`.
                - All other indices will result in a return value of None.
            engine (pntos.api.StandardFusionEngine | None): An optional parameter that may be provided to the
                new processor, such that the processor may interact with the fusion engine it
                is being used in (for example, to add/remove states). Set it to
                ``None`` when no engine is available for the processor to use.
            label (str): A string which will be used to populate the ``label`` field
                of the newly created processor. This ``label`` will be the unique
                name for the returned instance of a processor, and used to
                track the processor throughout its lifecycle. Note that it differs from
                :attr:`pntos.api.StandardStateModelProvider.processor_identifiers` which is the
                model's mechanism for selecting the *type* of processor to create.
            state_block_labels (list[str]): A list of strings which will be used to
                populate the ``state_block_labels`` field of the newly created
                processor.
            config_group (str | None): Indicates which (if any) parameter group in the
                registry may be used to obtain additional configuration values to
                generate the new processor. If the processor requires no
                outside configuration, ``config_group`` may be ``None``.

        Returns:
            StandardMeasurementProcessor | None: The newly created StandardMeasurementProcessor or ``None`` when no processor can be produced
            with the given ``processor_index``, ``engine``, and ``config_group``.
        """
        if engine is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Missing engine when creating new processor.'
            )
            return None

        if config_group is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Missing config_group when creating new processor.'
            )
            return None

        if processor_index == 0:
            config = config_from_registry(
                TimingInputConfig, self._mediator, config_group
            )
            assert config is not None

            return TimeMeasurementProcessor(
                self._mediator,
                label,
                state_block_labels,
                config.measurement_noise_sigma,
                config.input_offset_ns,
                config.residual_monitoring_threshold,
                config.coordinated,
                engine,
            )
        return None

    @override
    def new_block(
        self,
        block_index: int,
        engine: StandardFusionEngine | None,
        label: str,
        config_group: str | None,
    ) -> None:
        """No state blocks provided by this state model provider."""

    @override
    def new_virtual_block(
        self,
        virtual_block_index: int,
        source_label: str,
        target_label: str,
        config_group: str | None,
    ) -> VirtualStateBlock | None:
        """No virtual state blocks provided by this state model provider."""

"""An extension of the canonical Fusion plugin API."""

from abc import abstractmethod
from typing import Any, TypeVar

from pntos.api.extensions.plugins.fusion_strategy import Marking, MarkingType
from pntos.api.plugins.fusion import StandardFusionEngine


class MarkedFusionEngine(StandardFusionEngine):
    """
    An extension of the ``StandardFusionEngine`` that supports state marking.

    State marking is a mechanism that allows for individual states to be *marked*, or associated with one
    or more attributes such as a scale factor or status indicator. Each mark is described by the combination of a
    :class:`~pntos.api.extensions.MarkingType` enumeration with and optional
    :attr:`measure <pntos.api.extensions.Marking.param>` provided by the
    :class:`~pntos.api.extensions.Marking` class. The typical use case is for a fusion
    strategy to support one or more types of marks and vary its behavior based on mark status.

    Marks are managed in the same way that estimates of states are. They are not attached to the
    :class:`~pntos.api.StandardStateBlock` itself but rather tracked by the fusion engine and/or strategy.

    Note:
        When implementing or using a `MarkedFusionX` instance, there are a few best practices that should be followed
        to maximize how well various plugins will interact when combined without prior coordination:

        1. During initialization, default all supported marks to sane baseline values and/or disable them such that
        if no other component modifies any marks everything still works properly.

        2. Interpet :class:`~pntos.api.extensions.MarkingType` enums consistently; if your engine or strategy
        wants to do something unexpected with a :class:`~pntos.api.extensions.MarkingType` it may be better
        to add a new enum entry rather than reuse an existing one. This avoids other components setting marks of a
        given type and causing unexpected behavior.

        3. Related to (2), processors or similar that set marks may wish to typecheck the engine and/or strategy
        to make sure that setting marks will have the desired effect.
    """

    @abstractmethod
    def is_marking_type_supported(self, marking_type: MarkingType) -> bool:
        """
        Test if a :class:`~pntos.api.extensions.MarkingType` is supported by this instance.

        Args:
            marking_type (MarkingType): :class:`~pntos.api.extensions.MarkingType` to check for acceptance.

        Returns:
            True if ``marking_type`` is an acceptable :class:`~pntos.api.extensions.MarkingType`, False otherwise.
        """
        pass

    @abstractmethod
    def set_state_block_marks(
        self, block_label: str, marking_type: MarkingType, marks: list[Marking | None]
    ) -> None:
        """
        Apply :class:`~pntos.api.extensions.Marking` to a StateBlock.

        Args:
            block_label (str): :attr:`~pntos.api.StandardStateBlock.label` of the StateBlock to apply the ``marks`` to.
            marking_type (MarkingType): Type of :class:`~pntos.api.extensions.Marking` ``marks`` represent.
                Must be a supported :class:`~pntos.api.extensions.MarkingType` which may be determined by a call
                to :func:`is_marking_type_supported`. A None entry indicates the mark should be unset.
            marks (list[Marking]): List of :class:`~pntos.api.extensions.Marking` to apply to the StateBlock. Must
                be the same length as the number of states in the StateBlock referenced by ``block_label``.
        """
        pass

    @abstractmethod
    def get_state_block_marks(
        self, block_label: str, marking_type: MarkingType
    ) -> list[Marking | None] | None:
        """
        Get the current list of :class:`~pntos.api.extensions.Marking` of a given :class:`~pntos.api.extensions.MarkingType` associated with a StateBlock.

        Args:
            block_label (str): Label of the StateBlock to fetch marks from.
            marking_type (MarkingType): Type of :class:`~pntos.api.extensions.Marking` to retrieve. Must be a supported
                :class:`~pntos.api.extensions.MarkingType`, which may be determined by a call to
                :func:`is_marking_type_supported`.

        Returns:
            A :attr:`~pntos.api.StandardStateBlock.num_states`-length list of the requested
            :class:`~pntos.api.extensions.Marking`, or None if either ``block_label`` or ``marking_type`` are invalid.
            A None entry in the return indicates the mark is currently unset for the state at that index.
        """
        pass


ExtendedFusionEngineType = TypeVar(
    'ExtendedFusionEngineType', StandardFusionEngine, MarkedFusionEngine, Any
)

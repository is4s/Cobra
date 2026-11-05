"""An extension of the canonical Fusion Strategy plugin API."""

from abc import abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypeVar

from pntos.api.plugins.fusion_strategy import StandardFusionStrategy


class MarkingType(Enum):
    """Indicates a particular type of state marking and dictates how a :class:`~pntos.api.extensions.Marking` should be interpreted."""

    CONSIDER = 0
    """Indicates a 'considered' state, typically meaning an estimation algorithm will 'consider' the
    state uncertainty but not attempt to estimate a value for the state.
    """
    RBPF_PARTICLE = 1
    """Treat the state as a particle within a Rao-Blackwellized particle filter."""
    EKF_WEIGHT = 2
    """Scale the effective update to this by the param value- from 0 (no update) to 1 (regular 'full' update)."""
    SCALED = 3
    """A multiplicative scale factor is applied to the state."""
    SIGMA_THRESHOLD = 4
    """Trigger some action if the state 1-sigma uncertainty surpasses the param value."""


@dataclass
class Marking:
    """
    A state marking that consists of a simple parameterization value.

    Associating one or more of these to a state along with a :class:`~pntos.api.extensions.MarkingType`
    signals to a FusionStrategy that special handling is required. Not all strategies will support
    all, or any, marks. Each FusionStrategy that honors state marking should indicate what
    :class:`~pntos.api.extensions.MarkingType` are supported and how each :attr:`param`
    is interpreted.
    """

    param: float | None = None
    """A parameter value attached to the mark whose interpretation depends on the
    :class:`~pntos.api.extensions.MarkingType` it is associated with. For instance,
    the param attached to a :attr:`MarkingType.SCALED` indicates a scale factor to apply
    to a state, while for flag-type marks such as :attr:`MarkingType.CONSIDER` no ``param``
    value is required and may remain as None."""


class MarkedFusionStrategy(StandardFusionStrategy):
    """An extension of the ``StandardFusionStrategy`` that supports state marking."""

    @abstractmethod
    def is_marking_type_supported(self, marking_type: MarkingType) -> bool:
        """
        Test if a :class:`~pntos.api.extensions.MarkingType` is supported by this strategy.

        Args:
            marking_type (MarkingType) :class:`~pntos.api.extensions.MarkingType` to check for acceptance.

        Returns:
            True if ``marking_type`` is an acceptable :class:`~pntos.api.extensions.MarkingType`, False otherwise.
        """
        pass

    @abstractmethod
    def set_mark_slice(
        self, marking_type: MarkingType, marks: list[Marking | None], first_index: int
    ) -> None:
        """
        Overwrite the :class:`~pntos.api.extensions.Marking` s of type ``marking_type`` for a sequential series of states starting at ``first_index``.

        Args:
            marking_type (MarkingType): Type of :class:`~pntos.api.extensions.Marking` ``marks`` represent. Must
                be a supported :class:`~pntos.api.extensions.MarkingType`, which may be determined by a call to
                :func:`is_marking_type_supported`.
            marks (list[Marking]): List of :class:`~pntos.api.extensions.Marking` to apply. An None entry indicates
                 the mark at that index should be unset. A strategy shall interpret a None mark as a default.
            first_index (int): The index of the first :class:`~pntos.api.extensions.Marking` to overwrite.
        """
        pass

    @abstractmethod
    def get_marks(self, marking_type: MarkingType) -> list[Marking | None] | None:
        """
        Get the current list of :class:`~pntos.api.extensions.Marking` of a given :class:`~pntos.api.extensions.MarkingType`.

        Args:
            marking_type (MarkingType) Type of :class:`~pntos.api.extensions.Marking` to retrieve. Must be a
                supported :class:`~pntos.api.extensions.MarkingType`, which may be determined by a call to
                :func:`is_marking_type_supported`.

        Returns:
            A list of the requested :class:`~pntos.api.extensions.Marking`. The returned list is the
            same length as the number of states. Individual entries in the list are `None` if that
            state is not marked with the requested marking type. The list is None if ``marking_type`` is invalid.
        """
        pass


ExtendedFusionStrategyType = TypeVar(
    'ExtendedFusionStrategyType', StandardFusionStrategy, MarkedFusionStrategy, Any
)

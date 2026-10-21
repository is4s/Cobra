from typing import ClassVar

from pntos.api import Message
from pntos.cobra.extras.utils import PreprocessorManager
from pntos.cobra.internal import StandardMediator
from typing_extensions import override


class AdvancedMediator(StandardMediator):
    """
    Adds preprocessing on top of pntos.cobra.internal.StandardMediator.
    """

    _preprocessor_manager: ClassVar[PreprocessorManager | None] = None

    @override
    def process_pntos_message(self, message: Message) -> None:
        messages = [message]
        if self._preprocessor_manager is not None:
            messages = self._preprocessor_manager.preprocess_message(message)
            if messages is None:
                return

        for m in messages:
            super().process_pntos_message(m)

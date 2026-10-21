from dataclasses import dataclass

from pntos.cobra.config import ControllerConfig, PreprocessorConfig


@dataclass
class AdvancedControllerConfig(ControllerConfig):
    """Config for AdvancedControllerPlugin.

    Attributes:
        group (str): Inherited from ControllerConfig. Registry group in which to store this config.
        buffer_length_sec (float): Inherited from ControllerConfig. Length of measurement buffer (in seconds). Any measurements
            that are sequenced-streamed and not immediate-streamed will be buffered for this
            amount of time before being passed to the orchestration plugin.
        publish_interval (float): Inherited from ControllerConfig. Minimum time (in seconds) between requesting solutions
            from orchestration. If None, will not request any solution.
        auto_shutdown (bool): Inherited from ControllerConfig. If True, will automatically shut down once 'ready_to_shutdown'
            flag in 'controller/flags' group is set. Otherwise, will simply log a message
            informing the user the app is ready to shut down.
        preprocessors (tuple[PreprocessorConfig, ...] | None): Optional set of preprocessor configurations.
            Messages will be fed through this set of preprocessors prior to being buffered by the controller plugin.
            In contrast, preprocessors inside the orchestration plugin will reside after the buffer.
            If a preprocessor is modifying message timestamps, it should most likely be managed by the
            controller plugin so that the timestamps are modified prior to being sorted and buffered.
    """

    preprocessors: tuple[PreprocessorConfig, ...] | None = None

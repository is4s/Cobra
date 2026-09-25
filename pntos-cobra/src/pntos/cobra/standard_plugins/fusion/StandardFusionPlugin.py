import copy
from dataclasses import dataclass

import numpy as np
from aspn23 import TypeTimestamp
from numpy import float64
from numpy.typing import NDArray
from pntos import api
from pntos.api import (
    CrossCovariances,
    EstimateWithCovariance,
    EstimateWithCovarianceType,
    FusionEngineType,
    FusionPlugin,
    LoggingLevel,
    Mediator,
    Message,
    StandardDynamicsModel,
    StandardFusionStrategy,
    StandardMeasurementModel,
    StandardMeasurementProcessor,
    StandardStateBlock,
    VirtualStateBlock,
)
from pntos.cobra.config import FusionEngineConfig, config_from_registry
from pntos.cobra.utils import has_tov, validate_array
from typing_extensions import override

from .VirtualStateBlockManager import (
    VirtualStateBlockManager,
)


@dataclass
class stateblock_info:
    num_states: int
    start_index: int
    stop_index: int
    block: StandardStateBlock


class StandardFusionEngine(api.StandardFusionEngine):
    """
    A fusion engine designed to use data from multiple sensors and output a unified state estimate.
    """

    def __init__(
        self,
        mediator: Mediator,
        save_x_and_p_after_prop: bool,
        save_x_and_p_after_update: bool,
    ) -> None:
        """
        Args:
            mediator (Mediator): A :class:`pntos.api.Mediator` instance.
            save_x_and_p_after_prop: Whether to save state estimate and sigma to registry right after each propagate.
            save_x_and_p_after_update: Whether to save state estimate and sigma to registry right after each update.
        """
        self._time: TypeTimestamp = TypeTimestamp(0)  # property
        self._sb: dict[
            str, stateblock_info
        ] = {}  # Dictionary of stateblock information
        self._mp: dict[
            str, StandardMeasurementProcessor
        ] = {}  # Dictionary of measurement processors
        self._vsb_manager = VirtualStateBlockManager(mediator)
        self._num_states = 0
        self._mediator = mediator
        self._strategy: StandardFusionStrategy | None = None
        self._save_x_and_p_after_prop = save_x_and_p_after_prop
        self._save_x_and_p_after_update = save_x_and_p_after_update
        self._saved_state_labels: list[str] = []

    @property
    @override
    def time(self) -> TypeTimestamp:
        """The current time of the filter."""
        return self._time

    @time.setter
    @override
    def time(self, timestamp: TypeTimestamp) -> None:
        self._time = timestamp

    @property
    @override
    def strategy(self) -> StandardFusionStrategy | None:
        return self._strategy

    @strategy.setter
    @override
    def strategy(self, strategy: StandardFusionStrategy | None) -> None:
        self._strategy = strategy

    def _re_index_stateblocks(self) -> None:
        """
        Re-indexes the stateblocks, using the num_states field and the order to
        determine indices (zero-indexed).  This can be used whenever a dictionary
        entry (stateblock) is removed to correct the indexes to account for the
        removed stateblock.
        """
        # Get list of current stateblock labels
        sb_list = list(self._sb.keys())

        # Iterate through the stateblocks and use the num_states
        # field to calculate the new index values
        i_next = 0
        for this_key in sb_list:
            self._sb[this_key].start_index = i_next
            self._sb[this_key].stop_index = i_next + self._sb[this_key].num_states
            i_next = i_next + self._sb[this_key].num_states

    def _save_x_and_p_to_registry(self) -> None:
        assert self._strategy is not None
        estimate = self._strategy.estimate
        covariance = self._strategy.covariance

        if estimate is None or covariance is None:
            return

        with self._mediator.registry.batch_start('diagnostics') as kv:
            if not self._saved_state_labels:
                self._saved_state_labels = [''] * self.num_states
                for sb_label, info in self._sb.items():
                    for index in range(info.start_index, info.stop_index):
                        state_label = f'{sb_label}_state{index - info.start_index}'
                        self._saved_state_labels[index] = state_label
                kv['state_labels'] = self._saved_state_labels

            # clear time key so that registry callback will be triggered even if time doesn't change
            if 'time' in kv and kv['time'] == self.time.elapsed_nsec:
                del kv['time']
            kv['time'] = self.time.elapsed_nsec
            kv['estimate'] = estimate.flatten()
            kv['sigma'] = np.sqrt(np.diagonal(covariance))

    @property
    @override
    def num_states(self) -> int:
        return self._num_states

    @property
    @override
    def state_block_labels(self) -> list[str] | None:
        if self._num_states > 0:
            return list(self._sb.keys())
        self._mediator.log_message(LoggingLevel.WARN, 'No state blocks added.')
        return None

    @override
    def add_state_block(
        self,
        block: StandardStateBlock,
        initial_estimate_covariance: EstimateWithCovariance,
        cross_covariances: CrossCovariances | None = None,
    ) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        # Verify that the initial estimate and covariance are generic (standard),
        # because that's the only one currently supported
        if initial_estimate_covariance.type != EstimateWithCovarianceType.EWC_GENERIC:
            self._mediator.log_message(
                LoggingLevel.ERROR,
                'Current implementation of add_state_block only supports'
                ' EstimateWithCovarianceType.EWC_GENERIC. Attempted to insert'
                ' an estimate with covariance of type'
                f' {initial_estimate_covariance.type}.',
            )
            return  # Abort adding

        ###########################################################################
        # First, generate the new stateblock descriptor for the states we're adding
        ###########################################################################

        num_new_states = len(initial_estimate_covariance.estimate)

        # Index of the start of the new stateblock is the same as the number of current
        # states due to zero indexing
        num_cur_states = self._strategy.num_states
        new_sb = stateblock_info(
            block=block,
            num_states=num_new_states,
            start_index=num_cur_states,
            stop_index=num_cur_states + num_new_states,
        )

        ################################################
        # Calculate cross covariance matrix if necessary
        ################################################

        cross_cov_mat = None
        if cross_covariances is not None:
            # Initialize cross covariance matrix with zeros (upper diagonal portion)
            cross_cov_mat = np.zeros([num_cur_states, num_new_states])

            # Populate with the cross covariances provided
            for j in range(len(cross_covariances.block_labels)):
                cc_sb_label = cross_covariances.block_labels[j]

                if cc_sb_label in self._sb:
                    # Get stateblock descriptor for cross covariance stateblock
                    cross_sb = self._sb[cc_sb_label]

                    # Populate the part of the cross covariance matrix that corresponds
                    # with this stateblock label

                    # TODO: Is this not populating only the upper right terms?
                    # After looking how the strategy uses this cross covariance variable, it is only the upper right term,
                    # But I do not think that is clear in the add_state_block() description or in comments here either
                    cross_cov_mat[
                        cross_sb.start_index : cross_sb.stop_index,
                        new_sb.start_index : new_sb.stop_index,
                    ] = cross_covariances.cross_covariances[j]

                else:
                    self._mediator.log_message(
                        LoggingLevel.WARN,
                        f'Cross covariance label ({cc_sb_label}) requested in'
                        ' add_state_block does not exist.  No action taken.',
                    )

        #############################################################################################
        # Finally, add the new states using the fusion strategy and add the new stateblock descriptor
        #############################################################################################

        self._strategy.add_states(
            initial_estimate=initial_estimate_covariance.estimate,
            initial_covariance=initial_estimate_covariance.covariance,
            cross_covariance=cross_cov_mat,
        )

        self._num_states = self._num_states + num_new_states

        self._sb[block.label] = (
            new_sb  # Adds this sb descriptor to the end of the current list of stateblocks
        )

    @override
    def get_state_block_estimate(self, block_label: str) -> NDArray[float64] | None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        block_found = block_label in self._sb
        if not block_found:
            real_label = self._vsb_manager.get_start_block_label(block_label)
            if not real_label:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to obtain the state block estimate for VirtualStateBlock "{block_label}".',
                )
                return None
            if real_label not in self._sb:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to find the state block "{real_label}".',
                )
                return None
        else:
            real_label = block_label

        # Get the full state vector and extract the part needed
        full_estimate = self._strategy.estimate
        if full_estimate is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Unable to get estimate from strategy.'
            )
            return None

        this_sb = self._sb[real_label]
        est = full_estimate[this_sb.start_index : this_sb.stop_index]
        if block_found:
            return est
        return self._vsb_manager.convert_estimate(
            est, real_label, block_label, self.time
        )

    @override
    def get_state_block_covariance(self, block_label: str) -> NDArray[float64] | None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        block_found = block_label in self._sb
        if not block_found:
            real_label = self._vsb_manager.get_start_block_label(block_label)
            if not real_label:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to obtain the state block covariance for VirtualStateBlock "{block_label}".',
                )
                return None
            if real_label not in self._sb:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to find the state block "{real_label}".',
                )
                return None
        else:
            real_label = block_label

        # Get the full state vector and extract the part needed
        full_covariance = self._strategy.covariance
        if full_covariance is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Unable to get covariance from strategy.'
            )
            return None

        this_sb = self._sb[real_label]
        cov = full_covariance[
            this_sb.start_index : this_sb.stop_index,
            this_sb.start_index : this_sb.stop_index,
        ]
        if block_found:
            return cov

        full_estimate = self._strategy.estimate
        if full_estimate is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Unable to get estimate from strategy.'
            )
            return None
        est = full_estimate[this_sb.start_index : this_sb.stop_index]
        jac = self._vsb_manager.jacobian(est, real_label, block_label, self.time)
        if jac is None:
            return None
        return (jac @ cov) @ jac.T

    @override
    def get_state_block_cross_covariance(
        self, block_label1: str, block_label2: str
    ) -> NDArray[float64] | None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        block1_found = block_label1 in self._sb
        block2_found = block_label2 in self._sb
        if not block1_found:
            real_label1 = self._vsb_manager.get_start_block_label(block_label1)
            if not real_label1:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to obtain the state block estimate for VirtualStateBlock "{block_label1}".',
                )
                return None
            if real_label1 not in self._sb:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to find the state block "{real_label1}".',
                )
                return None
        else:
            real_label1 = block_label1
        if not block2_found:
            real_label2 = self._vsb_manager.get_start_block_label(block_label2)
            if not real_label2:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to obtain the state block estimate for VirtualStateBlock "{block_label2}".',
                )
                return None
            if real_label2 not in self._sb:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to find the state block "{real_label2}".',
                )
                return None
        else:
            real_label2 = block_label2

        # Get the full state vector and extract the part needed
        full_covariance = self._strategy.covariance
        if full_covariance is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Unable to get covariance from strategy.'
            )
            return None

        sb1 = self._sb[real_label1]
        sb2 = self._sb[real_label2]
        cov = full_covariance[
            sb1.start_index : sb1.stop_index, sb2.start_index : sb2.stop_index
        ]
        if block1_found and block2_found:
            return cov

        full_estimate = self._strategy.estimate
        if full_estimate is None:
            self._mediator.log_message(
                LoggingLevel.ERROR, 'Unable to get estimate from strategy.'
            )
            return None
        est1 = full_estimate[sb1.start_index : sb1.stop_index]
        est2 = full_estimate[sb2.start_index : sb2.stop_index]
        jac1 = self._vsb_manager.jacobian(est1, real_label1, block_label1, self.time)
        jac2 = self._vsb_manager.jacobian(est2, real_label2, block_label2, self.time)
        if jac1 is None or jac2 is None:
            return None
        return (jac1 @ cov) @ jac2.T

    @override
    def set_state_block_estimate(
        self, block_label: str, estimate: NDArray[float64]
    ) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        validate_array(estimate, self._mediator, 'estimate', dims=2, cols=1)

        if block_label not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'block label ({block_label}) requested in'
                ' set_state_block_estimate does not exist. No action taken.',
            )
            return

        # Get the desired stateblock descriptor
        this_sb = self._sb[block_label]

        if this_sb.num_states != len(estimate):
            self._mediator.log_message(
                LoggingLevel.WARN,
                'Size mismatch: The number of states in the stateblock with'
                f' label ({block_label}) is {this_sb.num_states}, but the'
                f' provided new estimate is of length {this_sb.num_states}. No'
                ' action taken.',
            )
            return

        # Make the change
        self._strategy.set_estimate_slice(estimate, this_sb.start_index)

    @override
    def set_state_block_covariance(
        self, block_label: str, covariance: NDArray[float64]
    ) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        if block_label not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'block label ({block_label}) requested in'
                ' set_state_block_covariance does not exist. No action taken.',
            )
            return
        # Get the desired stateblock descriptor
        this_sb = self._sb[block_label]

        validate_array(
            covariance,
            self._mediator,
            'covariance',
            dims=2,
            rows=this_sb.num_states,
            cols=this_sb.num_states,
        )

        # Make the change
        self._strategy.set_covariance_slice(
            new_covariance=covariance,
            first_row=this_sb.start_index,
        )

    @override
    def set_state_block_cross_covariance(
        self, block_label1: str, block_label2: str, covariance: NDArray[float64]
    ) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        if block_label1 not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'block_label1 ({block_label1}) requested in'
                ' set_state_block_cross_covariance does not exist. No action'
                ' taken.',
            )
            return
        # Get the desired stateblock descriptor
        sb1 = self._sb[block_label1]

        if block_label2 not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'block_label2 ({block_label2}) requested in'
                ' set_state_block_cross_covariance does not exist. No action'
                ' taken.',
            )
            return
        # Get the desired stateblock descriptor
        sb2 = self._sb[block_label2]

        validate_array(
            covariance,
            self._mediator,
            'covariance',
            dims=2,
            rows=sb1.num_states,
            cols=sb2.num_states,
        )

        # Change the part that is the shape of the covariance matrix
        self._strategy.set_covariance_slice(
            new_covariance=covariance,
            first_row=sb1.start_index,
            first_col=sb2.start_index,
        )

        # Change the transpose of that
        self._strategy.set_covariance_slice(
            new_covariance=covariance.T,
            first_row=sb2.start_index,
            first_col=sb1.start_index,
        )

    @override
    def remove_state_block(self, block_label: str) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        if block_label not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'Stateblock to be removed ({block_label}) does not exist.  No action taken.',
            )
            return

        # Remove the states from the fusion engine
        self._strategy.remove_states(
            first_index=self._sb[block_label].start_index,
            count=self._sb[block_label].num_states,
        )

        # Adjust the total number of states
        self._num_states = self._num_states - self._sb[block_label].num_states

        # Remove the stateblock descriptor from the sb dictionary
        del self._sb[block_label]

        # Re-index the stateblock dictionary indexes
        self._re_index_stateblocks()

    @property
    @override
    def virtual_state_block_target_labels(self) -> list[str] | None:
        return self._vsb_manager.get_virtual_state_block_labels()

    @override
    def has_virtual_state_block(self, vsb_target_label: str) -> bool:
        return vsb_target_label in self._vsb_manager._node_map

    @override
    def add_virtual_state_block(self, virtual_state_block: VirtualStateBlock) -> None:
        self._vsb_manager.add_virtual_state_block(virtual_state_block)

    @override
    def remove_virtual_state_block(self, vsb_target_label: str) -> None:
        self._vsb_manager.remove_virtual_state_block(vsb_target_label)

    @property
    @override
    def measurement_processor_labels(self) -> list[str] | None:
        if not self._mp.keys():
            return None
        return list(self._mp.keys())

    @override
    def add_measurement_processor(
        self, processor: StandardMeasurementProcessor
    ) -> None:
        if processor.label in self._mp:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'Measurement processor to be added ({processor.label}) already exists.  No action taken.',
            )
            return

        self._mp[processor.label] = processor

    @override
    def remove_measurement_processor(self, processor_label: str) -> None:
        if processor_label not in self._mp:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'Measurement processor to be removed ({processor_label}) does'
                ' not exist.  No action taken.',
            )
            return

        del self._mp[processor_label]

    @override
    def propagate(self, time: TypeTimestamp) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        if time.elapsed_nsec < self.time.elapsed_nsec:
            self._mediator.log_message(
                LoggingLevel.WARN,
                'Attempted to propagate backwards in time.  propagate_time ='
                f' {time.elapsed_nsec / 1e9:.9f}, filter_time ='
                f' {self.time.elapsed_nsec / 1e9:.9f}s.  No action taken.',
            )
            return

        if time.elapsed_nsec == self.time.elapsed_nsec:
            # No action needed, but we expect this to happen often, so no logging needed.
            return

        if self._num_states == 0:
            self._mediator.log_message(
                LoggingLevel.WARN,
                'Attempted to propagate a filter with zero states. No action taken.',
            )
            return

        # Generate the large matrices to be populated
        big_Phi = np.zeros([self._num_states, self._num_states])
        big_Qd = np.zeros([self._num_states, self._num_states])

        # loop through the stateblocks and generate the dynamics model and save off
        dynamics_model: dict[str, StandardDynamicsModel] = {}
        for label, sb_data in self._sb.items():
            dynamics = self._sb[label].block.generate_dynamics(
                gen_x_and_p_func=self.generate_x_and_p,
                time_from=self.time,
                time_to=time,
            )
            if dynamics is None:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    'Unable to generate dynamics model during propagate.',
                )
                return
            dynamics_model[label] = dynamics

            # Populate the big_Phi portion
            big_Phi[
                sb_data.start_index : sb_data.stop_index,
                sb_data.start_index : sb_data.stop_index,
            ] = dynamics_model[label].Phi
            big_Qd[
                sb_data.start_index : sb_data.stop_index,
                sb_data.start_index : sb_data.stop_index,
            ] = dynamics_model[label].Qd

        # Now, make the full propagation function big_g(x) as a combination of all of the small
        # propagation functions g(x)
        def big_g(x_in: NDArray[float64]) -> NDArray[float64]:
            x_out = np.zeros(x_in.shape, dtype=float64)

            # Iterate through all of the stateblocks and propagate the states just for
            # that stateblock
            for label, sb_data in self._sb.items():
                x_out[sb_data.start_index : sb_data.stop_index] = dynamics_model[
                    label
                ].g(x_in[sb_data.start_index : sb_data.stop_index])

            return x_out

        # Assemble the dynamics model for all of the states together
        big_dynamics_model = StandardDynamicsModel(g=big_g, Phi=big_Phi, Qd=big_Qd)

        # Propagate using the fusion strategy
        self._strategy.propagate(big_dynamics_model)
        self.time = time

        if self._save_x_and_p_after_prop:
            self._save_x_and_p_to_registry()

    @override
    def update(self, processor_label: str, message: Message) -> None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        # Verify processor exists
        if processor_label not in self._mp:
            self._mediator.log_message(
                LoggingLevel.ERROR,
                'Attempted process measurement, but measurement processor'
                f' ({processor_label}) does not exist. No action taken.',
            )
            return

        # Call propagate, which handles the error handling and figures out if
        # propagation is needed
        assert has_tov(message.wrapped_message)
        self.propagate(message.wrapped_message.time_of_validity)

        measurement_model = self._mp[processor_label].generate_model(
            message=message, gen_x_and_p_func=self.generate_x_and_p
        )
        if measurement_model is None:
            return

        # Make full size H matrix
        full_H = np.zeros([measurement_model.H.shape[0], self._num_states])

        # Populate the full size H matrix from the values in the measurement processors's H
        # Also calculate the total number of states included in the measurement processor's
        # state_block_labels.
        mp_num_states = 0
        vsb_labels = (
            set(self.virtual_state_block_target_labels)
            if self.virtual_state_block_target_labels is not None
            else {}
        )
        for label in self._mp[processor_label].state_block_labels:
            real_label = self.get_real_label(label)
            if real_label is None:
                self._mediator.log_message(
                    LoggingLevel.ERROR,
                    f'Unable to populate H with the jacobian from block "{label}"',
                )
                return
            stop_index = mp_num_states + self._sb[real_label].num_states
            sub_H: NDArray[float64] | None = measurement_model.H[
                :, mp_num_states:stop_index
            ]
            if label in vsb_labels:
                sub_H = self._vsb_manager.convert_H(self, real_label, label, sub_H)
                if sub_H is None:
                    return
            full_H[
                :, self._sb[real_label].start_index : self._sb[real_label].stop_index
            ] = sub_H
            mp_num_states = stop_index

        # Make the h(x) function that operates on the full x rather than just the
        # x specified by the measurement processor's state_block_labels
        def full_h(full_x: NDArray[float64]) -> NDArray[float64]:
            # Make the x matrix that the measurement processor h(x) is expecting
            x_mp = np.zeros([mp_num_states, 1], dtype=float64)
            start_index = 0  # start index of the next stateblock
            for label in self._mp[processor_label].state_block_labels:
                real_label = self.get_real_label(label)
                if real_label is None:
                    self._mediator.log_message(
                        LoggingLevel.ERROR,
                        f'Unable to find block "{label}".',
                    )
                    return x_mp
                # Pull out the relevant portions of the full x matrix and insert
                # them into the x_mp
                est: NDArray[float64] | None = full_x[
                    self._sb[real_label].start_index : self._sb[real_label].stop_index
                ]
                if label not in self._sb:
                    est = self._vsb_manager.convert_estimate(
                        est,
                        real_label,
                        label,
                        self.time,
                    )
                    if est is None:
                        self._mediator.log_message(
                            LoggingLevel.ERROR,
                            f'Unable to obtain the set of states for block "{real_label}".',
                        )
                        return x_mp
                x_mp[start_index : start_index + self._sb[real_label].num_states] = est
                start_index += self._sb[real_label].num_states

            # Calculate and return the h(x) output
            return measurement_model.h(x_mp)

        # From the above, generate the measurement model that operates on all of the states
        big_measurement_model = StandardMeasurementModel(
            z=measurement_model.z, h=full_h, H=full_H, R=measurement_model.R
        )

        # Use the fusion strategy to update the states
        self._strategy.update(measurement_model=big_measurement_model)

        if self._save_x_and_p_after_update:
            self._save_x_and_p_to_registry()

    def get_real_label(self, label: str) -> str | None:
        """
        Takes a block label in and returns the real label associated with the block.
        If `label` corresponds to a :class:`pntos.api.VirtualStateBlock` the label
        of the starting block for the virtual transformation will be returned.
        If `label` corresponds to a :class:`pntos.api.StandardStateBlock` then
        `label` will be returned as is.
        """
        real_label: str | None = label
        if label not in self._sb:
            real_label = self._vsb_manager.get_start_block_label(label)
        return real_label

    @override
    def peek_ahead(
        self, time: TypeTimestamp, block_labels: list[str]
    ) -> EstimateWithCovariance | None:
        # Check that time is not before filter time
        if time.elapsed_nsec < self.time.elapsed_nsec:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'Peek ahead time ({time.elapsed_nsec / 1e9:.9f}s) is before'
                f' filter time ({self.time.elapsed_nsec / 1e9:.9f}s).',
            )
            return None

        if time.elapsed_nsec == self.time.elapsed_nsec:
            return self.generate_x_and_p(block_labels)

        # Make sure there is at least one block_label
        if len(block_labels) == 0:
            self._mediator.log_message(
                LoggingLevel.WARN, 'No block labels for peek_ahead().'
            )
            return None

        # Verify that all of the block labels correspond to a state block that has been
        # added to the fusion engine
        for label in block_labels:
            if label not in self._sb:
                self._mediator.log_message(
                    LoggingLevel.WARN,
                    f'In peek_ahead(), the state block label "{label}" does'
                    ' not match any stateblock loaded into the fusion engine.',
                )
                return None

        # Make a copy of the the fusion engine (which includes the strategy)
        peekahead_fusion = copy.deepcopy(self)

        # Propagate
        peekahead_fusion.propagate(time=time)

        # Pull out the desired states
        return peekahead_fusion.generate_x_and_p(block_labels=block_labels)

    @override
    def generate_x_and_p(
        self, block_labels: list[str]
    ) -> EstimateWithCovariance | None:
        assert self._strategy is not None, 'FusionStrategy has not been set'
        # Make sure there is at least one block_label
        if len(block_labels) == 0:
            self._mediator.log_message(
                LoggingLevel.WARN, 'No block labels for generate_x_and_p().'
            )
            return None

        # Verify that all of the block labels correspond to a state block that has been
        # added to the fusion engine
        vsb_labels = (
            set(self.virtual_state_block_target_labels)
            if self.virtual_state_block_target_labels is not None
            else {}
        )
        for label in block_labels:
            if label not in self._sb and label not in vsb_labels:
                self._mediator.log_message(
                    LoggingLevel.WARN,
                    f'In generate_x_and_p(), the state block label "{label}"'
                    ' does not match any stateblock loaded into the fusion'
                    ' engine.',
                )
                return None

        est = np.array([], dtype=float64)
        for label in block_labels:
            sub_est = self.get_state_block_estimate(label)
            if sub_est is None:
                return None
            est = np.append(est, sub_est)
        est.shape = (est.size, 1)
        cov = self.build_joint_covariance(block_labels, len(est))
        if cov is None:
            return None

        return EstimateWithCovariance(
            type=EstimateWithCovarianceType.EWC_GENERIC,
            estimate=est,
            covariance=cov,
        )

    def build_joint_covariance(
        self, block_labels: list[str], size: int
    ) -> NDArray[float64] | None:
        cov_out = np.zeros((size, size))
        num_labels = len(block_labels)
        row0 = 0
        col0 = 0
        sb0_num_states = 0
        # Example cov for 3 state blocks, A,B, C:
        #
        # A  A  A  AB AB AB AC AC AC
        # A  A  A  AB AB AB AC AC AC
        # A  A  A  AB AB AB AC AC AC
        # AB AB AB B  B  B  BC BC BC
        # AB AB AB B  B  B  BC BC BC
        # AB AB AB B  B  B  BC BC BC
        # AC AC AC BC BC BC C  C  C
        # AC AC AC BC BC BC C  C  C
        # AC AC AC BC BC BC C  C  C
        for i in range(num_labels):
            row0 += sb0_num_states
            col0 = row0
            for j in range(i, num_labels):
                if i == j:
                    block = self.get_state_block_covariance(block_labels[i])
                else:
                    block = self.get_state_block_cross_covariance(
                        block_labels[i], block_labels[j]
                    )
                if block is None:
                    return None
                # If i == j:
                #   block = cov of current state block
                #   sb0 and sb1 refer to the same state block
                # else:
                #   block = cross-cov b/w state block 0 and state block 1
                sb0_num_states, sb1_num_states = block.shape
                row1 = row0 + sb0_num_states
                col1 = col0 + sb1_num_states
                cov_out[row0:row1, col0:col1] = block

                if i != j:
                    cov_out[col0:col1, row0:row1] = block.T

                col0 = col1
        return cov_out

    @override
    def give_state_block_aux_data(
        self, block_label: str, aux: list[Message | None]
    ) -> None:
        if block_label not in self._sb:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'State block ({block_label}) identified in'
                ' give_state_block_aux_data() does not exist.',
            )
            return

        self._sb[block_label].block.receive_aux_data(aux)

    @override
    def give_measurement_processor_aux_data(
        self, processor_label: str, aux: list[Message | None]
    ) -> None:
        if processor_label not in self._mp:
            self._mediator.log_message(
                LoggingLevel.WARN,
                f'State block ({processor_label}) identified in'
                ' give_measurement_processor_aux_data() does not exist.',
            )
            return

        self._mp[processor_label].receive_aux_data(aux)

    @override
    def give_virtual_state_block_aux_data(
        self, target_label: str, aux: list[Message | None]
    ) -> None:
        self._vsb_manager.give_virtual_state_block_aux_data(target_label, aux)


class StandardFusionPlugin(FusionPlugin):
    """
    A fusion plugin that provides instances of fusion engines.
    """

    _mediator: Mediator

    def __init__(self, identifier: str) -> None:
        """
        A Fusion Plugin

        Args:
            identifier (str): The plugin identifier passed to the
                :meth:`pntos.api.CommonPlugin.identifier` field.
        """
        self.identifier = identifier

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
    def is_fusion_type_supported(self, fusion_type: type[FusionEngineType]) -> bool:
        return fusion_type == api.StandardFusionEngine

    @override
    def new_fusion_engine(
        self, fusion_type: type[FusionEngineType]
    ) -> FusionEngineType | None:
        if self.is_fusion_type_supported(fusion_type):
            config = config_from_registry(
                FusionEngineConfig, self._mediator, FusionEngineConfig.group
            )
            assert config is not None

            return StandardFusionEngine(
                self._mediator,
                config.save_x_and_p_after_prop,
                config.save_x_and_p_after_update,
            )

        self._mediator.log_message(
            LoggingLevel.ERROR,
            f'Fusion strategy type {fusion_type.__name__} not currently'
            ' supported. Make sure to call'
            ' FusionPlugin.is_fusion_type_supported before requesting a new'
            ' fusion strategy.',
        )
        return None

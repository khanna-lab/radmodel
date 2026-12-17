import os
from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl
from mpi4py import MPI
from repast4py import logging, schedule, util

from .common import (
    DEAD,
    EXPOSED,
    HOSPITALIZED,
    INFECTED_ASYMP,
    INFECTED_SYMP,
    PRESYMPTOMATIC,
    RECOVERED,
    STATE_ENUM,
    SUSCEPTIBLE,
    TICKS_PER_DAY,
    searchsorted2d,
)
from .population import (
    P_CURRENT_PLACE_IDX,
    P_NEXT_STATE_T_IDX,
    P_STATE_IDX,
    Places,
)


@dataclass
class Counts:
    susceptible: int = 0
    exposed: int = 0
    presymp: int = 0
    infected_symp: int = 0
    infected_asymp: int = 0
    recovered: int = 0
    hospitalized: int = 0
    dead: int = 0

    newly_susceptible: int = 0
    newly_exposed: int = 0
    newly_presymp: int = 0
    newly_infected_symp: int = 0
    newly_infected_asymp: int = 0
    newly_recovered: int = 0
    newly_hospitalized: int = 0
    newly_dead: int = 0

    def reset(self):
        self.susceptible = 0
        self.exposed = 0
        self.presymp = 0
        self.infected_symp = 0
        self.infected_asymp = 0
        self.recovered = 0
        self.hospitalized = 0
        self.dead = 0

        self.newly_susceptible = 0
        self.newly_exposed = 0
        self.newly_presymp = 0
        self.newly_infected_symp = 0
        self.newly_infected_asymp = 0
        self.newly_recovered = 0
        self.newly_hospitalized = 0
        self.newly_dead = 0


class CountsByPlaceLogger:
    def __init__(self, log_fname):
        self.log_fname = util.find_free_filename(log_fname)

        with open(self.log_fname, "w") as fin:
            fin.write("tick,place_id,person_count,inf_count\n")

    def log_counts(self, tick, places):
        """TODO set up logging"""
        return
        # with open(self.log_fname, "a") as fin:
        #     fin.writelines(
        #         f"{tick},{self.reverse_map[idx]},{vals[0]},{vals[1]}\n"
        #         for idx, vals in enumerate(places.get_all_counts())
        #     )


class Model:
    def __init__(
        self,
        comm: MPI.Intracomm,
        schedule_data: pl.DataFrame,
        agent_data: pl.DataFrame,
        place_data: Places,
        stoe: float,
        trans_matrix_file: os.PathLike,
        duration_matrix: pl.DataFrame,
        rng: np.random.Generator,
        params: dict[str, Any],
    ):
        """Initialize the model with the given parameters.

        Parameters
        ==========
        comm : MPI.Intracomm
            The MPI communicator.
        schedule_data : pl.DataFrame
            A dataframe containing a row per schedule per timestep.
        agent_data : pl.DataFrame
            This dataframe contains the data for each agent in the population,
            including current state, next state transition time, and current place.
        place_data : Places
            This object contains place data and methods to update counts of agents.
        stoe : float
            The standard time of exposure.
        trans_matrix : pl.DataFrame
            The transition matrix.
        duration_matrix : pl.DataFrame
            The duration matrix.
        rng : np.random.Generator
            The random number generator.
        params : dict[str, Any]
            The model parameters.
        """
        self.rng = rng
        self.schedule_data = schedule_data
        self.place_data = place_data

        self.stoe: np.float32 = np.float32(stoe)
        self.trans_matrix: pl.DataFrame = create_trans_matrix(trans_matrix_file)
        self.duration_matrix: pl.DataFrame = duration_matrix
        self.params = params
        self.comm = comm

        self._init_logging(comm, params)
        self._init_schedule(comm)
        self._init_agents(agent_data)
        self._init_exposed(params["init_exposed"])
        # TODO fix _log (currently relies on too many things to be changed)
        # self._log(0)

    def _init_agents(self, agent_data: pl.DataFrame):
        """Initiates model agents. This merges the other agent data with their full schedule.

        Parameters
        ==========
        person_data: pl.DataFrame
            Agent information.
        """
        # filter the schedule to current t, then join the unpivoted table
        # join schedule to correct agents
        self.agent_data = agent_data
        self.current_agent_data = agent_data.join(
            self.schedule_data.filter(pl.col("t") == 0), on="schedule_id"
        )

    def _init_exposed(self, n_exposed: int):
        """Initiates exposed agents.

        Parameters
        ==========
        n_exposed: int
            Number of agents to expose

        """
        # randomly select agent states
        self.current_agent_data = self.current_agent_data.with_columns(
            state=self.rng.permutation(
                ["susceptible"] * (self.agent_data.shape[0] - n_exposed)
                + ["exposed"] * n_exposed
            ),
        ).with_columns(state=pl.col("state").cast(STATE_ENUM))

        max_int = np.iinfo(np.uint32).max
        self.current_agent_data = (
            self.current_agent_data.join(self.duration_matrix, on="state", how="left")
            .with_columns(
                pl.struct(["k", "scale"])
                .map_batches(
                    lambda s: pl.Series(
                        self.rng.gamma(s.struct.field("k"), s.struct.field("scale"))
                        * TICKS_PER_DAY
                    ),
                    return_dtype=pl.Float64,
                )
                .fill_nan(pl.lit(max_int))
                .cast(pl.Int64)
                .alias("next_transition")
            )
            .drop(["k", "scale"])
        )

    def _init_logging(self, comm: MPI.Intracomm, params: dict):
        log_file = params["counts_log_file"]
        self.counts = Counts()
        loggers = logging.create_loggers(self.counts, op=MPI.SUM, rank=comm.Get_rank())
        self.data_set = logging.ReducingDataSet(loggers, comm, log_file)

        place_log_file = params["places_log_file"]
        self.counts_by_place = CountsByPlaceLogger(place_log_file)

    def _init_schedule(self, comm):
        self.runner = schedule.init_schedule_runner(comm)
        self.runner.schedule_repeating_event(1, 1, self.step)
        self.runner.schedule_stop(self.params["stop.at"])
        self.runner.schedule_end_event(self.at_end)
        # write at the end of every day (4 * 24)
        self.runner.schedule_repeating_event(96.1, 96, self.data_set.write)

    def at_end(self) -> None:
        self.data_set.close()

    def select_next_place(self, tick: int) -> None:
        """Select the next place for each person based on their schedule.

        Parameters
        ==========
        tick: int
            The current tick in the simulation.
        """
        agent_data = self.agent_data.join(
            self.schedule_data.filter(pl.col("t") == tick % TICKS_PER_DAY).with_columns(
                current_place_type=pl.col("place_type")
            ),
            on="schedule_id",
        )

        # get agent location at current time
        self.current_agent_data = (
            agent_data.drop("current_place")
            .unpivot(
                on=["evening_act", "cell", "cafeteria", "morning_act", "afternoon_act"],
                index=~pl.selectors.by_name(
                    ["evening_act", "cell", "cafeteria", "morning_act", "afternoon_act"]
                ),
                value_name="current_place",
            )
            .filter(pl.col("current_place_type") == pl.col("variable"))
            .drop("variable")
        )
        # get total and infected counts for each state and place
        self.place_data.update_counts(self.current_agent_data)
        self.place_data.update_infected_counts(self.current_agent_data)

    def get_durations(self, state, tick: int) -> pl.Expr:
        """Randomly draw durations for each agent."""
        # for state in STATE_ENUM.categories:
        #     yield (pl.col(""))
        return (
            pl.when(pl.col("state") == state)
            .then(
                pl.lit(
                    (
                        self.rng.gamma(
                            *self.duration_matrix[state],
                            size=len(self.current_agent_data),
                        )
                        * TICKS_PER_DAY
                        + tick  # get duration and add current time
                    ).astype(int)
                )
            )
            .otherwise(pl.col("next_transition"))
            .alias("next_transition")
        )

    def transition(self, tick: int):
        """Transitions agents

        Parameters
        ==========
        tick: int
        The current tick in the simulation.

        """

        # Combine the probability matrix with the current agents
        agent_data_with_prob = (
            self.current_agent_data.select(["agent_id", "state", "next_transition"])
            .join(self.trans_matrix, on="state", how="left")
            .filter(pl.col("next_transition") == tick)
        )

        # choose next agent state. see https://stackoverflow.com/questions/79185070/how-to-sample-values-based-on-probabilities-with-polars-like-numpy-random-choice
        tmp = agent_data_with_prob.drop(["agent_id", "state"])
        cols = np.array(tmp.columns)
        cum_prob = np.add.accumulate(tmp.to_numpy(), axis=1)
        r = np.random.random(len(cum_prob))
        agent_data_with_prob = agent_data_with_prob.with_columns(
            random=cols[searchsorted2d(cum_prob, r)]
        ).select(["agent_id", "random"])

        # join the current agent data with the newly selected updated states
        self.current_agent_data = (
            self.current_agent_data.join(
                agent_data_with_prob, on=pl.col("agent_id"), how="left"
            )
            .with_columns(pl.col("state").alias("previous_state"))
            .with_columns(
                pl.col("random")
                .fill_null(pl.col("previous_state"))
                .alias("state")
                .cast(STATE_ENUM)
            )
            .join(self.duration_matrix, on="state", how="left")
            .with_columns(
                pl.struct(["k", "scale"])
                .map_batches(
                    lambda s: pl.Series(
                        self.rng.gamma(s.struct.field("k"), s.struct.field("scale"))
                        * TICKS_PER_DAY
                        + tick
                    ),
                    return_dtype=pl.Float64,
                )
                .fill_nan(pl.col("next_transition"))
                .cast(pl.Int64)
                .alias("next_transition")
            )
        ).drop(["random", "previous_state", "k", "scale"])

    def update_disease_state(self, tick: int) -> None:
        # TODO this needs to be updated to calculate based on a df + the place counts e.g.
        # for location:
        #    if location.infected > 0 and location.susceptible > 0
        #        use stoe to mark some susceptibles as exposed
        #        (exposed set?)
        #        mark how long to next transition
        #        if agent has transition time, calculate if becomes infected (presymptomatic) or back to susceptible

        # row indices of susceptibles - calc if exposed
        sus_idxs = np.nonzero(self.person_data[:, P_STATE_IDX] == SUSCEPTIBLE)[0]
        n_sus = sus_idxs.shape[0]
        # get the place row indices for all the susceptibles
        sus_place_idxs = self.person_data[sus_idxs, P_CURRENT_PLACE_IDX]
        # each row corresponds to person, cols are total person count, infected count
        # .ix_ applies the column indices to each row index
        counts = self.place_data.get_counts(sus_place_idxs)
        # array of n_sus stoe probs - if no one in place, then set prob to 0
        # TODO: risk and shielding scaling
        stoe_p = np.full((n_sus,), self.stoe, dtype=np.float32) * (counts[:, 1] > 0)
        # if tick >= 317:
        #     print(self.place_data[:, PL_INFECTED_COUNT_IDX])
        #     print(counts)
        #     print(self.stoe)
        #     print(stoe_p)
        # sus_idxs[self ...] removes the indexes that don't pass the condition (random draw <= stoe_p)
        stoe_idxs = sus_idxs[self.rng.random(n_sus) <= stoe_p]
        # set state to exposed for those that passed
        np.put(self.person_data[:, P_STATE_IDX], stoe_idxs, EXPOSED)
        self.counts.newly_exposed += stoe_idxs.shape[0]

        # set the how long to stay exposed
        k, scale = self.duration_matrix[EXPOSED]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            stoe_idxs,
            tick + self.rng.gamma(k, scale, stoe_idxs.shape[0]) * TICKS_PER_DAY,
        )

        # get non_susceptibles whose next transition time == tick
        candidates_idxs = np.nonzero(
            (self.person_data[:, P_STATE_IDX] != SUSCEPTIBLE)
            & (self.person_data[:, P_NEXT_STATE_T_IDX] == tick)
        )[0]
        n_candidates = candidates_idxs.shape[0]

        # Compute n_candidates updated states from the transition matrix
        updated_states = (
            self.trans_matrix[self.person_data[candidates_idxs, P_STATE_IDX]]
            > self.rng.random((n_candidates, 1))
        ).argmax(1)
        # Update the states
        np.put(self.person_data[:, P_STATE_IDX], candidates_idxs, updated_states)

        # Set next transition tick for candidates
        duration_candidates = candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == PRESYMPTOMATIC
        ]
        k, scale = self.duration_matrix[PRESYMPTOMATIC]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            duration_candidates,
            tick
            + self.rng.gamma(k, scale, duration_candidates.shape[0]) * TICKS_PER_DAY,
        )
        self.counts.newly_presymp += duration_candidates.shape[0]

        duration_candidates = candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == INFECTED_SYMP
        ]
        k, scale = self.duration_matrix[INFECTED_SYMP]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            duration_candidates,
            tick
            + self.rng.gamma(k, scale, duration_candidates.shape[0]) * TICKS_PER_DAY,
        )
        self.counts.newly_infected_symp += duration_candidates.shape[0]

        duration_candidates = candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == INFECTED_ASYMP
        ]
        k, scale = self.duration_matrix[INFECTED_ASYMP]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            duration_candidates,
            tick
            + self.rng.gamma(k, scale, duration_candidates.shape[0]) * TICKS_PER_DAY,
        )
        self.counts.newly_infected_asymp += duration_candidates.shape[0]

        duration_candidates = candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == HOSPITALIZED
        ]
        k, scale = self.duration_matrix[HOSPITALIZED]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            duration_candidates,
            tick
            + self.rng.gamma(k, scale, duration_candidates.shape[0]) * TICKS_PER_DAY,
        )
        self.counts.newly_hospitalized += duration_candidates.shape[0]

        duration_candidates = candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == RECOVERED
        ]
        k, scale = self.duration_matrix[RECOVERED]
        np.put(
            self.person_data[:, P_NEXT_STATE_T_IDX],
            duration_candidates,
            tick
            + self.rng.gamma(k, scale, duration_candidates.shape[0]) * TICKS_PER_DAY,
        )
        self.counts.newly_recovered += duration_candidates.shape[0]

        self.counts.newly_dead += candidates_idxs[
            self.person_data[candidates_idxs, P_STATE_IDX] == DEAD
        ].shape[0]

    def run(self):
        self.runner.execute()

    def _log(self, tick):
        # sum of persons in categories with np.count_nonzero
        # np.count_nonzero(self.person_data[:, P_STATE_IDX] == SUSCEPTIBLE)
        self.counts.susceptible += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == SUSCEPTIBLE
        )
        self.counts.exposed += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == EXPOSED
        )
        self.counts.presymp += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == PRESYMPTOMATIC
        )
        self.counts.infected_symp += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == INFECTED_SYMP
        )
        self.counts.infected_asymp += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == INFECTED_ASYMP
        )
        self.counts.recovered += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == RECOVERED
        )
        self.counts.hospitalized += np.count_nonzero(
            self.person_data[:, P_STATE_IDX] == HOSPITALIZED
        )
        self.counts.dead += np.count_nonzero(self.person_data[:, P_STATE_IDX] == DEAD)

        self.data_set.log(tick)
        self.counts_by_place.log_counts(tick, self.place_data)

    def step(self) -> None:
        # TODO I think this needs to iterate through each agent and 1. update disease state, 2. update location
        self.counts.reset()

        tick = int(self.runner.tick())
        self.select_next_place(tick)
        self.update_disease_state(tick)
        # TODO fix _log
        self._log(tick)


def create_duration_matrix(params: dict[str, float]) -> pl.DataFrame:
    return pl.from_dicts(
        [
            {
                "state": "exposed",
                "k": params["exposed_duration_k"],
                "scale": params["exposed_duration_mean"] / params["exposed_duration_k"],
            },
            {
                "state": "infected_asymp",
                "k": params["asymptomatic_duration_k"],
                "scale": params["asymptomatic_duration_mean"]
                / params["asymptomatic_duration_k"],
            },
            {
                "state": "infected_symp",
                "k": params["symptomatic_duration_k"],
                "scale": params["symptomatic_duration_mean"]
                / params["symptomatic_duration_k"],
            },
            {
                "state": "presymptomatic",
                "k": params["presymptomatic_duration_k"],
                "scale": params["presymptomatic_duration_mean"]
                / params["presymptomatic_duration_k"],
            },
            {
                "state": "hospitalized",
                "k": params["hospital_duration_k"],
                "scale": params["hospital_duration_mean"]
                / params["hospital_duration_k"],
            },
            {
                "state": "recovered",
                "k": params["recovered_duration_k"],
                "scale": params["recovered_duration_mean"]
                / params["recovered_duration_k"],
            },
        ],
        schema_overrides={"state": STATE_ENUM},
    )


def create_trans_matrix(transition_matrix_file: os.PathLike) -> pl.DataFrame:
    """Reads in a transition matrix file.

    Parameters
    ==========
    transition_matrix_file: str
        .yaml file containing transition matrix information

    Returns
    =======
    pl.Dataframe
        Dataframe containing disease state transition probabilities
    """
    # Note: type ignored because the type hinting for polars read_json needs updating
    return pl.read_json(
        transition_matrix_file,  # type: ignore
        schema_overrides={"state": STATE_ENUM},
    ).fill_null(0)

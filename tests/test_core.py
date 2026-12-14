from unittest.mock import patch

import numpy as np
import polars as pl
from mpi4py import MPI
from polars.testing import assert_frame_equal, assert_series_equal

from radmodel.core import Model, create_duration_matrix, create_trans_matrix, transition
from radmodel.population import create_schedules


def test_init_model(model_params, residents, places_obj):
    schedule = create_schedules(model_params["schedule_file"])
    with patch("numpy.random.default_rng") as mock_default_rng:
        mock_results = np.array(
            ["exposed"] * model_params["init_exposed"]
            + ["susceptible"] * (len(residents) - model_params["init_exposed"])
        )
        mock_rng = mock_default_rng.return_value
        mock_rng.permutation.return_value = mock_results
        mock_rng.gamma.return_value = list(
            range(10000)
        )  # want unique values for each rng.gamma call
        rng = np.random.default_rng()
        fresh_model = Model(
            comm=MPI.COMM_WORLD,
            schedule_data=schedule,
            agent_data=residents,
            place_data=places_obj,
            stoe=model_params["stoe"],
            trans_matrix_file=model_params["transition_matrix_file"],
            duration_matrix=create_duration_matrix(model_params),
            rng=rng,
            params=model_params,
        )

    assert fresh_model.agent_data.shape == (100, 11)
    assert fresh_model.agent_data.columns == [
        "module_id",
        "schedule_id",
        "cafeteria",
        "morning_act",
        "afternoon_act",
        "evening_act",
        "agent_id",
        "cell",
        "state",
        "next_transition",
        "current_place",
    ]
    assert sorted(fresh_model.current_agent_data.columns) == sorted(
        [
            "module_id",
            "schedule_id",
            "cafeteria",
            "morning_act",
            "afternoon_act",
            "evening_act",
            "agent_id",
            "cell",
            "state",
            "next_transition",
            "current_place",
            "start",
            "end",
            "place_type",
            "risk",
            "t",
        ]
    )
    assert fresh_model.current_agent_data.shape[0] == 100
    exposed = fresh_model.current_agent_data.filter(pl.col("state") == "exposed")
    assert len(exposed) == model_params["init_exposed"], (
        f"Number of exposed agents should be {model_params['init_exposed']}. Got {len(exposed)}."
    )
    assert len(exposed.select(pl.col("next_transition")).unique()) == len(
        exposed.select(pl.col("next_transition"))
    ), "Next transition values should be varied."
    assert_series_equal(
        fresh_model.current_agent_data["state"].cast(pl.String),
        pl.Series("state", mock_results),
    )


def test_select_next_place_cell(fresh_model):
    # All agents in cell at t=0
    fresh_model.select_next_place(0)
    joined = fresh_model.current_agent_data.join(fresh_model.agent_data, on="agent_id")
    assert_frame_equal(
        joined,
        joined.filter(pl.col("cell") == pl.col("current_place")),
    )


def test_select_next_place_cafeteria(fresh_model):
    fresh_model.select_next_place(24)
    joined = fresh_model.current_agent_data.join(fresh_model.agent_data, on="agent_id")
    assert_frame_equal(
        joined,
        joined.filter(pl.col("cafeteria") == pl.col("current_place")),
    )


def test_select_next_place_morning(fresh_model):
    # agent morning activities
    fresh_model.select_next_place(28)
    joined = fresh_model.current_agent_data.join(fresh_model.agent_data, on="agent_id")
    assert_frame_equal(
        joined,
        joined.filter(pl.col("morning_act") == pl.col("current_place")),
    )
    assert len(joined.unique("current_place")) != 1, (
        "All agents should not have same morning activities."
    )
    assert len(joined.unique("current_place")) != len(joined), (
        "Morning activities should not be fully unique."
    )


def test_transition(model_params, residents, places_obj):
    schedule = create_schedules(model_params["schedule_file"])
    with patch("numpy.random.default_rng") as mock_default_rng:
        mock_results = np.array(
            ["exposed"] * model_params["init_exposed"]
            + ["susceptible"] * (len(residents) - model_params["init_exposed"])
        )
        mock_rng = mock_default_rng.return_value
        mock_rng.permutation.return_value = mock_results
        mock_rng.gamma.return_value = list(
            range(10000)
        )  # want unique values for each rng.gamma call
        rng = np.random.default_rng()
        fresh_model = Model(
            comm=MPI.COMM_WORLD,
            schedule_data=schedule,
            agent_data=residents,
            place_data=places_obj,
            stoe=model_params["stoe"],
            trans_matrix_file=model_params["transition_matrix_file"],
            duration_matrix=create_duration_matrix(model_params),
            rng=rng,
            params=model_params,
        )

    trans_matrix = create_trans_matrix(fresh_model.params["transition_matrix_file"])
    transition(fresh_model.current_agent_data, trans_matrix)
    # exposed_agents = fresh_model.current_agent_data.filter(pl.col("state") == "exposed")
    # susceptible_agents = fresh_model.current_agent_data.filter(
    #     pl.col("state") == "susceptible"
    # )

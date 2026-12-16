import os
from unittest.mock import patch

import numpy as np
import pytest
from mpi4py import MPI
from pandas import read_csv

from genpop import generate_agents, generate_layout
from radmodel.core import Model, create_duration_matrix
from radmodel.layout import Layout
from radmodel.population import Places, create_residents, create_schedules


@pytest.fixture(scope="session")
def fresh_layout(tmp_path_factory):
    d = tmp_path_factory.mktemp("layout")
    generate_layout.generate_places(
        "./tests/test_params/module_no_overflow.yaml",
        os.path.join(str(d), "places.csv"),
    )
    layout = Layout()
    layout.load_places(str(d))
    return layout


@pytest.fixture(scope="session")
def places(tmp_path_factory):
    d = tmp_path_factory.mktemp("layout")
    generate_layout.generate_places(
        "./tests/test_params/module_no_overflow.yaml",
        os.path.join(str(d), "places.csv"),
    )
    return read_csv(os.path.join(str(d), "places.csv"))


@pytest.fixture(scope="session")
def params_no_overflow():
    return generate_layout.get_params("./tests/test_params/module_no_overflow.yaml")[
        "facility"
    ]


@pytest.fixture(scope="session")
def agents(tmp_path_factory, rng):
    d = tmp_path_factory.mktemp("agents")
    return generate_agents.generate_agents(
        100, "./tests/test_params", rng, os.path.join(str(d), "residents.csv")
    )


@pytest.fixture(scope="session")
def model_params(tmp_path_factory):
    params = generate_layout.get_params("./tests/test_params/radmodel_params.yaml")
    params["schedule_file"] = "./tests/test_params/schedules.csv"
    params["places_file"] = "./tests/test_params/places.csv"
    params["residents_file"] = "./tests/test_params/residents.csv"
    d = tmp_path_factory.mktemp("outputs")
    params["output_dir"] = d
    params["counts_log_file"] = os.path.join(str(d), "counts.csv")
    params["places_log_file"] = os.path.join(str(d), "counts_by_place.csv")
    return params


@pytest.fixture(scope="session")
def mock_results(model_params, residents):
    return np.array(
        ["exposed"] * model_params["init_exposed"]
        + ["susceptible"] * (len(residents) - model_params["init_exposed"])
    )


@pytest.fixture()
def fresh_model_no_mock(model_params, places_obj, residents, mock_results, rng):
    schedule = create_schedules(model_params["schedule_file"])
    rng = np.random.default_rng()
    return Model(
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


@pytest.fixture()
def fresh_model(model_params, places_obj, residents, mock_results, rng):
    schedule = create_schedules(model_params["schedule_file"])
    with patch("numpy.random.default_rng") as mock_default_rng:
        mock_rng = mock_default_rng.return_value
        mock_rng.permutation.return_value = mock_results
        mock_rng.gamma.return_value = np.array(
            [i / 10 for i in range(100)]
        )  # want unique values for each rng.gamma call
        rng = np.random.default_rng()
        return Model(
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


@pytest.fixture(scope="session")
def residents():
    return create_residents("./tests/test_params/residents.csv")


@pytest.fixture(scope="session")
def places_obj(fresh_layout):
    return Places(fresh_layout.place_data)


@pytest.fixture(scope="session")
def rng():
    return np.random.default_rng(0)

import polars as pl
from polars.testing import assert_frame_equal, assert_series_equal


def test_init_model(model_params, fresh_model, mock_results, residents, places_obj):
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
    ), (
        f"Next transition values should be varied. Currently all {exposed.select(pl.col('next_transition')).unique().item()}"
    )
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


def test_transition(fresh_model_no_mock):
    fresh_model_no_mock.current_agent_data = (
        fresh_model_no_mock.current_agent_data.with_columns(
            next_transition=pl.when(pl.col("state") == "susceptible")
            .then(100)
            .otherwise(0)
        )
    )
    pre_transition_agents = fresh_model_no_mock.current_agent_data
    fresh_model_no_mock.transition(0)
    agents = fresh_model_no_mock.current_agent_data.join(
        pre_transition_agents, on="agent_id"
    )
    # test susceptibles stay susceptible
    assert (
        agents.filter(pl.col("state_right") == "susceptible")
        .with_columns(
            pl.when(pl.col("state") == "susceptible")
            .then(True)
            .otherwise(False)
            .alias("truth")
        )
        .select(pl.col("truth").all())
        .item()
    ), (
        "Some susceptible agents have incorrect assignment after transmission. Should all be susceptible"
    )

    assert (
        agents.filter(pl.col("state_right") == "exposed")
        .with_columns(
            pl.when(pl.col("state").is_in(["presymptomatic", "infected_asymp"]))
            .then(True)
            .otherwise(False)
            .alias("truth")
        )
        .select(pl.col("truth").all())
        .item()
    )

    assert (
        pre_transition_agents.columns == fresh_model_no_mock.current_agent_data.columns
    )


def test_transition_wrong_timestep(fresh_model):
    fresh_model.current_agent_data = fresh_model.current_agent_data.with_columns(
        next_transition=0
    )
    agents = fresh_model.current_agent_data
    fresh_model.transition(1)
    agents = fresh_model.current_agent_data.join(agents, on="agent_id")
    # test susceptibles stay susceptible
    assert (
        agents.filter(pl.col("state_right") == "susceptible")
        .with_columns(
            pl.when(pl.col("state") == "susceptible")
            .then(True)
            .otherwise(False)
            .alias("truth")
        )
        .select(pl.col("truth").all())
        .item()
    ), (
        "Some susceptible agents have incorrect assignment after transmission. Should all be susceptible"
    )

    assert (
        agents.filter(pl.col("state_right") == "exposed")
        .with_columns(
            pl.when(pl.col("state") == "exposed")
            .then(True)
            .otherwise(False)
            .alias("truth")
        )
        .select(pl.col("truth").all())
        .item()
    ), "Agent state should not update if transition time does not match current tick"

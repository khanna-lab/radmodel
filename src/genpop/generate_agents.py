import os

import numpy as np
import polars as pl

from radmodel.common import TICK_DURATION, TICKS_PER_DAY
from radmodel.layout import Layout


def generate_agents(
    num_persons: int,
    places_file: str | os.PathLike,
    rng: np.random.Generator,
    output_file: str | None = None,
    save_output: bool = True,
) -> pl.DataFrame:
    """Generate agents with the given parameters.

    Parameters
    ==========
    num_persons: int
        number of agents to generate
    places_file: str | os.PathLike
        Path to a .csv file containing places
    rng: np.random.Generator
        Random number generator to use for this function
    output_file: str | os.PathLike
        Path to save outputs
    save_output: bool
        Whether to save the outputs

    Returns
    =======
    pl.Dataframe
        Agent data
    """
    print("Warning: Using Single Schedule 0")

    layout = Layout.load_from_csv(places_file)
    n_mods = len(layout.modules)
    agents_per_module = num_persons // n_mods
    cells_per_module = layout.gp_count // n_mods

    # generate activities for each agent
    place_types = [item.place_id for item in layout.shared_places.values()]
    morning = rng.choice(place_types, size=num_persons)
    afternoon = rng.choice(place_types, size=num_persons)
    evening = rng.choice(place_types, size=num_persons)

    # create base dataframe
    agents_df = pl.DataFrame(
        {
            "module_id": np.repeat(
                [module_id for module_id in layout.modules], agents_per_module
            ),
            "schedule_id": 0,
            "cafeteria": 0,  # TODO I'm still not sure how to handle cafeteria
            "morning_act": pl.Series(morning),
            "afternoon_act": pl.Series(afternoon),
            "evening_act": pl.Series(evening),
        }
    )

    # add agent ids, and cell numbers to dataframe
    agents_df = agents_df.with_columns(
        agent_id=pl.int_range(pl.len()),
        cell=pl.col("module_id").cum_count().over("module_id") % cells_per_module,
    )

    if save_output:
        agents_df.write_csv(output_file)

    return agents_df


def generate_schedule(schedule_id: int, rng: np.random.Generator) -> pl.DataFrame:
    """Generates a schedule for an agent.

    Parameters
    ==========
    schedule_id: int
        A number indicating the baseline schedule the agent adheres to
    rng: np.random.Generator
        The random number generator

    Returns
    pl.DataFrame
        Schedule information
    """
    ticks_per_hour = 60 // TICK_DURATION

    acts = {
        "schedule_id": schedule_id,
        "start": [0, 19 * ticks_per_hour],
        "place_type": ["cell", "cell"],
        "risk": 1,
    }

    # Define schedule mealtimes
    breakfast = rng.choice([6, 7])
    lunch = rng.choice([11, 12, 13])
    dinner = rng.choice([17, 18])

    acts["start"] += [
        breakfast * ticks_per_hour,
        lunch * ticks_per_hour,
        dinner * ticks_per_hour,
    ]
    acts["place_type"] += ["cafeteria"] * 3

    # randomly generate activity times
    morning_acts = [a * ticks_per_hour for a in range(breakfast + 1, lunch)]
    acts["start"] += morning_acts
    acts["place_type"] += ["morning_act"] * len(morning_acts)
    for a in range(lunch + 1, dinner):
        acts["start"].append(a * ticks_per_hour)
        acts["place_type"].append(
            rng.choice(["outdoor", "afternoon_act", "afternoon_act"])
        )

    acts_df = pl.DataFrame(acts)

    # Get the "start" of the next schedule row and use it to create the "end" of each row
    acts_df = (
        acts_df.sort(by="start")
        .with_columns(pl.col("start").shift(-1).alias("end_tmp"))
        .with_columns(  # accounts for last schedule row, which should end at midnight
            end=pl.when(pl.col("end_tmp").is_null())
            .then(TICKS_PER_DAY)
            .otherwise(pl.col("end_tmp"))
        )
        .drop("end_tmp")
    )
    # TODO are there evening acts?

    return acts_df


def generate_schedules(
    num_schedules: int, output_file: str, rng: np.random.Generator
) -> pl.DataFrame:
    """Generates all baseline schedules.

    Parameters
    ==========
    num_schedules: int
        Number of different schedules to produce
    output_file: str
        File location to save.
    rng: np.random.Generator
        The random number generator
    """
    dfs = pl.concat([generate_schedule(i, rng) for i in range(num_schedules)])
    dfs.write_csv(output_file)
    return dfs

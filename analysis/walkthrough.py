"""Step through model setup and movement on main, in plain language.

Run from the repo root: uv run python -i analysis/walkthrough.py
Press Enter to move on. At the end, the tables stay loaded for you to explore.
"""

"""To run, at first clone
export CC=mpicc MPICC=mpicc CXX=mpicxx
uv sync
"""
import random
import textwrap
from pathlib import Path
from types import SimpleNamespace

import polars as pl

from genpop.generate_agents import generate_agents, generate_schedule
from genpop.generate_layout import generate_places
from radmodel import population
from radmodel.core import Model
from radmodel.layout import Layout

pl.Config(tbl_rows=25, tbl_cols=12, tbl_width_chars=150, tbl_hide_column_data_types=True,
          tbl_hide_dataframe_shape=True)
random.seed(1)
OUT = Path("output/walkthrough")
OUT.mkdir(parents=True, exist_ok=True)


def step(title, what):
    input(f"\n--- Press Enter for: {title} ")
    print(f"\n{'=' * 72}\n{title.upper()}\n")   
    print(textwrap.fill(what, 72) + "\n")


def notice(text):
    print("\n" + textwrap.fill("What to notice: " + text, 72))


def hhmm(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


# 1. Layout
step("1. The facility", "The model first builds a list of every place in the facility: "
     "cells, each module's dayroom and shower, and shared places like the dining rooms "
     "and gym. Each place gets an ID number; each type of place has its own range.")
generate_places("params/module_definition.yaml", OUT / "places.csv")
places = Layout.load_from_csv(OUT).place_data
name = dict(zip(places["place_id"], places["name"]))
print(places.group_by(kind="type", detail="subtype").agg(
    how_many=pl.len(), ids_from=pl.col("place_id").min(), ids_to=pl.col("place_id").max()
).sort("ids_from"))
print("\nShared places:")
print(places.filter(pl.col("type") == "shared").select(id="place_id", place="name"))

# 2. Residents
step("2. The residents", "Next it creates 1,200 residents, 120 per module. Each gets a "
     "cell, a place to eat, and one place each for morning, afternoon and evening "
     "activities, drawn at random once for the whole run.")
generate_agents(1200, OUT, OUT / "residents.csv")
residents = population.create_residents(OUT / "residents.csv")
cols = ["cell", "cafeteria", "morning_act", "afternoon_act", "evening_act"]
print("One resident from each of the first 5 modules, with place names instead of IDs:")
print(residents.group_by("module_id", maintain_order=True).head(1).head(5).select(
    "agent_id", pl.col("module_id").replace_strict(name).alias("module"),
    *[pl.col(c).replace_strict(name) for c in cols]))
notice("Residents of every module are assigned cells in module A (#43), "
       "and everyone eats in place 0, which is a cell (#45).")

# 3. Schedule
step("3. The daily schedule", "Everyone follows one timetable. Each row says from what "
     "minute of the day residents go to which kind of place (their cell, their meal "
     "place, or their morning or afternoon activity).")
blocks = generate_schedule(0)
blocks.write_csv(OUT / "schedule_raw.csv")
try:
    population.create_schedules(OUT / "schedule_raw.csv")
except Exception as e:
    print(f"Loading it as generated fails ({type(e).__name__}): it has no 'end' column (#68).")
blocks = blocks.sort("start").with_columns(end=pl.col("start").shift(-1, fill_value=1440))
blocks.write_csv(OUT / "schedule.csv")
schedule = population.create_schedules(OUT / "schedule.csv")
print("\nWith 'end' added and sorted, the day looks like this:")
print(blocks.select(start=pl.col("start").map_elements(hhmm, return_dtype=pl.String),
                    end=pl.col("end").map_elements(hhmm, return_dtype=pl.String),
                    go_to="place_type"))
notice("The model expands this to one row per minute (0 to 1,439), "
       "but steps in 15-minute ticks (#64).")

# 4. Movement
step("4. Moving residents", "Each tick, select_next_place looks up the schedule, moves "
     "every resident to the matching place, and counts people per place. Here we call "
     "the model's own function one tick at a time.")
m = SimpleNamespace(agent_data=residents, schedule_data=schedule,
                    place_data=population.Places(places))


def move(tick, note=""):
    """Run the model's select_next_place for one tick and summarize."""
    Model.select_next_place(m, tick)
    a, pd = m.current_agent_data, m.place_data.place_data
    where = dict(a["current_place_type"].value_counts().rows()) if a.height else {}
    print(f"\nTick {tick} reads minute {tick} ({hhmm(tick % 1440)}). {note}")
    print(f"  Residents placed: {a.height} {where}")
    print(f"  Places still in the count table: {pd.height} of {places.height}")


print("09:00 is tick 36 (36 x 15 minutes), but the lookup uses minute 36:")
move(36)
notice("Everyone is still in their cell at 'nine'. Also, the count table now "
       "only has the 58 occupied cells; empty places were dropped (#67).")

step("5. Moving by minutes instead", "Same function, but given the minute each "
     "block starts, as the schedule intends.")
first = dict(blocks.group_by("place_type").agg(pl.col("start").min()).iter_rows())
for kind in ["cafeteria", "morning_act", "outdoor", "cell"]:
    if kind in first:
        move(first[kind], f"First {kind} block.")
notice("Meals put everyone in one cell (#45); 'outdoor' places nobody (#46); "
       "the count table keeps shrinking and does not recover (#67).")

step("6. After day 15", "A 30-day run has 2,880 ticks, but the schedule only has "
     "minutes 0 to 1,439.")
move(1500, "This is day 16.")
notice("From day 16 on, nobody is placed anywhere (#64).")

print("\nDone. To explore: places, residents, blocks, m.current_agent_data, "
      "m.place_data.place_data. Try move(540).")

"""Movement-only run of the new layout and schedule (no disease, no MPI).

Mirrors core.Model.select_next_place, but maps each 15-min tick to the
schedule's minute of day. Outdoor blocks have no place, so those residents
drop out of that tick (as in the model).

Usage (repo root): python analysis/run_movement.py <out_dir> [n_days] [seed]
"""
import random
import sys
from pathlib import Path

import numpy as np
import polars as pl

from genpop.generate_agents import generate_agents, generate_schedule
from genpop.generate_layout import generate_places

ACTS = ["cell", "cafeteria", "morning_act", "afternoon_act", "evening_act"]
TICK, PER_DAY, N = 15, 96, 1200

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
days = int(sys.argv[2]) if len(sys.argv) > 2 else 1
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
random.seed(seed)
np.random.seed(seed)

# Inputs from the genpop generators
generate_places("params/module_definition.yaml", out / "places.csv")
places = pl.read_csv(out / "places.csv").select("place_id", "name", "type")
agents = generate_agents(N, out, save_output=False)
sched = generate_schedule(0).sort("start")
sched = sched.with_columns(end=pl.col("start").shift(-1, fill_value=1440))
sched.write_csv(out / "schedule.csv")

# Where everyone is at each tick
frames = []
for tick in range(days * PER_DAY):
    minute = (tick % PER_DAY) * TICK
    now = sched.filter((pl.col("start") <= minute) & (pl.col("end") > minute))
    frames.append(
        agents.join(now.select("schedule_id", ptype="place_type"), on="schedule_id")
        .unpivot(on=ACTS, index=["agent_id", "module_id", "ptype"], value_name="place_id")
        .filter(pl.col("variable") == pl.col("ptype"))
        .select("agent_id", "module_id", "ptype", "place_id", tick=pl.lit(tick))
    )
locs = pl.concat(frames).join(places, on="place_id", how="left")
locs.write_parquet(out / "locations.parquet")

# 1. Occupancy by place and hour (cells pooled; 'unmapped' = dropped residents)
lab = (
    pl.when(pl.col("ptype") == "cafeteria").then(pl.lit("dining (placeholder)"))
    .when(pl.col("type") == "cell").then(pl.lit("all cells"))
    .otherwise(pl.col("name"))
)
per_tick = locs.group_by("tick", lab.alias("place")).len()
ticks = pl.DataFrame({"tick": range(days * PER_DAY)})
present = ticks.join(locs.group_by("tick").len(), on="tick", how="left").fill_null(0)
missing = present.select("tick", place=pl.lit("unmapped"), len=N - pl.col("len"))
occ = (
    pl.concat([per_tick, missing.cast(per_tick.schema)])
    .with_columns(hour=(pl.col("tick") % PER_DAY) // 4)
    .group_by("place", "hour").agg(residents=pl.col("len").sum() / (4 * days))
    .sort("place", "hour")
)
occ.write_csv(out / "occupancy_by_hour.csv")

# 2. Cell check at 02:00: occupants per cell and modules per cell
night = locs.filter(pl.col("tick") == 8, pl.col("type") == "cell")
cells = night.group_by("place_id").agg(n=pl.len(), n_modules=pl.col("module_id").n_unique())
cells.group_by("n", "n_modules").len(name="cells").sort("n").write_csv(out / "cells.csv")

# 3. Module mixing by place type: person-hours/day co-located (ordered pairs)
mods = places.filter(pl.col("type") == "module").select(module_id="place_id", module="name")
n = locs.group_by("tick", "ptype", "place_id", "module_id").len()
pairs = n.join(n, on=["tick", "ptype", "place_id"], suffix="_j").with_columns(
    pairs=pl.when(pl.col("module_id") == pl.col("module_id_j"))
    .then(pl.col("len") * (pl.col("len") - 1))
    .otherwise(pl.col("len") * pl.col("len_j"))
)
mix = (
    pairs.group_by("ptype", "module_id", "module_id_j").agg(person_hours=pl.col("pairs").sum() / (4 * days))
    .join(mods, on="module_id").join(mods.rename({"module_id": "module_id_j", "module": "module_j"}), on="module_id_j")
    .select("ptype", "module", "module_j", "person_hours").sort("ptype", "module", "module_j")
)
mix.write_csv(out / "module_mixing.csv")
print(f"Wrote {out}: {locs.height:,} location rows over {days} day(s)")

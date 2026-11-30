"""Movement-only comparison of module mixing designs (no disease, no MPI).

Designs: none (no pairing), fixed (A+B, C+D, ...), rotating (round robin,
new pairs every 14 days). All designs share the same assumptions:
- residents sleep in their own module's cells (2 per cell, 4 triple-bunked cells per module)
- meals: five 15-minute sittings in the two large dining rooms (White 2013);
  paired designs give each pair one sitting (order rotates daily) and split it
  at random between rooms; 'none' draws each resident's sitting and room daily
- activity blocks: 6 places (visiting room removed); a pair shares one place
  per block; under 'none' each resident draws a place
- outdoor blocks: everyone in the yard (reported separately; risk assumed ~0)
Meal and activity times come from genpop's schedule generator.

Usage (repo root): python analysis/run_designs.py <out_dir> [n_days] [seed]
"""
import random
import sys
from pathlib import Path

import numpy as np
import polars as pl

from genpop.generate_agents import generate_schedule
from genpop.generate_layout import generate_places

PER_DAY, PER_MOD, ROUND_DAYS = 96, 120, 14
ACT_PLACES = ["gym", "yard", "education_building", "industries_building", "chapel", "barber"]
DESIGNS = ["none", "fixed", "rotating"]

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
days = int(sys.argv[2]) if len(sys.argv) > 2 else 28
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
random.seed(seed)
rng = np.random.default_rng(seed)

# Layout
generate_places("params/module_definition.yaml", out / "places.csv")
places = pl.read_csv(out / "places.csv")
pid = dict(zip(places["name"], places["place_id"]))
mods = places.filter(pl.col("type") == "module").sort("name")
mod_ids, mod_names = mods["place_id"].to_list(), [n[-1] for n in mods["name"]]

# Residents in their own module's cells
rows = []
for m in mod_ids:
    cells = places.filter(pl.col("parent_id") == m, pl.col("subtype") == "gp")["place_id"].to_list()
    beds = cells * 2 + list(rng.choice(cells, PER_MOD - 2 * len(cells), replace=False))
    rows += [(m, c) for c in beds]
agents = pl.DataFrame(rows, schema=["module", "cell"], orient="row").with_row_index("agent")
n = agents.height
mod_of = agents["module"].to_numpy()
cell_of = agents["cell"].to_numpy()

# Daily template: each 15-min tick is cell, meal sitting, activity block or outdoor
sched = generate_schedule(0).sort("start").with_columns(end=pl.col("start").shift(-1, fill_value=1440))
kind, idx = ["cell"] * PER_DAY, [0] * PER_DAY
b = 0
for r in sched.iter_rows(named=True):
    if r["place_type"] in ("morning_act", "afternoon_act", "outdoor"):
        k = "act" if r["place_type"] != "outdoor" else "outdoor"
        for t in range(r["start"] // 15, r["end"] // 15):
            kind[t], idx[t] = k, b
        b += 1
for r in sched.filter(pl.col("place_type") == "cafeteria").iter_rows(named=True):
    for s in range(5):  # sittings override the first tick of the next block
        kind[r["start"] // 15 + s], idx[r["start"] // 15 + s] = "meal", s
n_blocks = b


def pairs_for(design, day):
    if design == "fixed":
        return [(i, i + 1) for i in range(0, 10, 2)]
    rnd = (day // ROUND_DAYS) % 9  # circle method: 9 rounds cover all 45 pairs
    rot = list(range(1, 10))
    rot = rot[rnd:] + rot[:rnd]
    return [(0, rot[0])] + [(rot[i], rot[9 - i]) for i in range(1, 5)]


def day_locations(design, day):
    """Place and place type for every resident at every tick of one day."""
    if design == "none":
        sitting = rng.integers(0, 5, n)
        act = rng.integers(0, len(ACT_PLACES), (n, n_blocks))
    else:
        pair_of = np.empty(10, int)
        for k, (a, c) in enumerate(pairs_for(design, day)):
            pair_of[[a, c]] = k
        mi = np.searchsorted(mod_ids, mod_of)
        sitting = (pair_of[mi] + day) % 5
        act = np.stack([rng.permutation(len(ACT_PLACES))[pair_of[mi]] for _ in range(n_blocks)], 1)
    room = np.where(rng.random(n) < 0.5, pid["dining_room_1"], pid["dining_room_2"])
    acts = np.array([pid[p] for p in ACT_PLACES])
    place = np.empty((n, PER_DAY), int)
    ptype = []
    for t in range(PER_DAY):
        if kind[t] == "meal":
            here = sitting == idx[t]
            place[:, t] = np.where(here, room, cell_of)
        elif kind[t] == "act":
            place[:, t] = acts[act[:, idx[t]]]
        elif kind[t] == "outdoor":
            place[:, t] = pid["yard"]
        else:
            place[:, t] = cell_of
        ptype.append(kind[t])
    return pl.DataFrame({
        "agent": np.repeat(np.arange(n), PER_DAY),
        "module": np.repeat(mod_of, PER_DAY),
        "tick": np.tile(np.arange(PER_DAY), n) + day * PER_DAY,
        "place": place.ravel(),
        "kind": np.tile(ptype, n),
    }).with_columns(
        kind=pl.when(pl.col("place").is_in(cell_of.tolist())).then(pl.lit("cell")).otherwise("kind")
    )


summary, reach_rows = [], []
for design in DESIGNS:
    mix_days = []
    reached = np.eye(10, dtype=bool)  # module i reached by module j via time-respecting contact
    for day in range(days):
        loc = day_locations(design, day)
        cnt = loc.group_by("tick", "kind", "place", "module").len()
        pr = cnt.join(cnt, on=["tick", "kind", "place"], suffix="_j").with_columns(
            ph=pl.when(pl.col("module") == pl.col("module_j"))
            .then(pl.col("len") * (pl.col("len") - 1)).otherwise(pl.col("len") * pl.col("len_j")) / 4
        )
        mix_days.append(pr.group_by("kind", "module", "module_j").agg(pl.col("ph").sum()))
        # Reachability through dining and activity contact (not cells or yard time)
        adj = np.zeros((10, 10), bool)
        for r in pr.filter(pl.col("kind").is_in(["meal", "act"])).select("module", "module_j").unique().iter_rows():
            adj[np.searchsorted(mod_ids, r[0]), np.searchsorted(mod_ids, r[1])] = True
        reached = reached | (reached.astype(int) @ adj.astype(int) > 0)
        reach_rows.append({"design": design, "day": day + 1, "modules_reached": reached.sum(1).mean()})
    mix = pl.concat(mix_days).group_by("kind", "module", "module_j").agg(person_hours=pl.col("ph").sum() / days)
    names = dict(zip(mod_ids, mod_names))
    mix.with_columns(
        pl.col("module").replace_strict(names), pl.col("module_j").replace_strict(names)
    ).sort("kind", "module", "module_j").write_csv(out / f"mixing_{design}.csv")
    for k in ["meal", "act", "outdoor", "cell"]:
        s = mix.filter(pl.col("kind") == k)
        between = s.filter(pl.col("module") != pl.col("module_j"))["person_hours"].sum()
        tot = s["person_hours"].sum()
        summary.append({"design": design, "kind": k, "person_hours_per_day": tot,
                        "share_other_modules": between / tot if tot else None})

pl.DataFrame(summary).write_csv(out / "summary.csv")
pl.DataFrame(reach_rows).write_csv(out / "reachability.csv")
print(pl.DataFrame(summary))
print(pl.DataFrame(reach_rows).filter(pl.col("day").is_in([1, 7, 14, 28])))

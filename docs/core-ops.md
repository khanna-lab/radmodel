# Core operations

How a model run works on `main` (commit `987311e`, Nov 30, 2026). Steps 1–5 (layout, residents, schedule, setup, movement) are documented here. Steps 6–8 (exposure, progression, logging) are being rewritten (#58, #60, #61) and will be added once merged. Links point to the exact lines at that commit.

```
genpop                          radmodel (each 15-minute tick)
-----------------------------   ----------------------------------------
1. places.csv   (layout)        5. move      select_next_place
2. residents    (people)        6. expose    update_disease_state  [WIP]
3. schedules    (timetable)     7. progress  update_disease_state  [WIP]
4. setup        Model.__init__  8. log       _log                  [WIP]
```

One tick is 15 minutes (`TICK_DURATION`), so a day is 96 ticks and the default run (`stop.at` = 2,880) is 30 days ([common.py L3–4](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/common.py#L3-L4)).

## 1. Facility layout

`genpop create_places` reads [`params/module_definition.yaml`](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/params/module_definition.yaml) and writes one row per place to `places.csv` ([generate_layout.py L13](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/genpop/generate_layout.py#L13)).

- 10 modules (A to J), each with 2 tiers of 29 cells (580 general population cells), a dayroom and a shower.
- Shared places: two dining rooms, gym, yard, education, industries, chapel and barber; medical (20 isolation cells) and segregation (30 restrictive housing cells).
- Place IDs are assigned in blocks: cells from 0, subplaces (dayrooms, showers) from 1000, shared places from 2000. The facility and module IDs follow the shared places ([L40–43](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/genpop/generate_layout.py#L40-L43)), so adding or removing a shared place shifts them (#66).

The model loads this file with `Layout.load_from_csv("data/")` ([`__main__.py` L14](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/__main__.py#L14)), so it must be run from the repo root with `data/places.csv` present.

## 2. Residents

`genpop create_persons` builds one row per resident ([generate_agents.py L10–68](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/genpop/generate_agents.py#L10-L68)):

| Column | Meaning | Current value |
|---|---|---|
| `module_id` | Housing module | 120 residents per module |
| `schedule_id` | Which timetable to follow | 0 for everyone |
| `cell` | Where to sleep | 0–57 index within the module, used as a place ID (#43) |
| `cafeteria` | Where to eat | 0, a placeholder (#45) |
| `morning_act`, `afternoon_act`, `evening_act` | Activity places | Drawn at random from the shared places, once per run |

`create_residents` then adds `state` ("susceptible") and `next_transition`, and sets `current_place` to the cell ([population.py L128–167](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/population.py#L128-L167)).

## 3. Schedule

`generate_schedule` writes one timetable as a list of blocks, each with a start minute and a place type ([generate_agents.py L71–112](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/genpop/generate_agents.py#L71-L112)):

- Cell overnight, and from 19:00.
- Breakfast at 6:00 or 7:00, lunch at 11:00, 12:00 or 13:00, dinner at 17:00 or 18:00 (drawn once).
- Hourly `morning_act` blocks between breakfast and lunch.
- Hourly afternoon blocks between lunch and dinner, each `outdoor` with probability 1/3, otherwise `afternoon_act`.

`create_schedules` expands each block to one row per minute, `t` = start to end ([population.py L26–43](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/population.py#L26-L43)). It needs an `end` column, which the generator does not write, so generated schedules do not load as is.

## 4. Setup

`__main__.run` loads the schedule, places and residents, builds the duration and transition matrices from the parameters, and creates the `Model` ([`__main__.py` L10–34](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/__main__.py#L10-L34)). `Model.__init__` then:

- seeds `init_exposed` residents as exposed, with gamma-distributed durations in ticks ([core.py L164–194](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/core.py#L164-L194));
- schedules `step` every tick, a stop at `stop.at`, and a daily write of the counts ([core.py L205–211](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/core.py#L205-L211)).

Each tick, `step` calls `select_next_place`, then `update_disease_state`, then `_log` ([core.py L399–407](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/core.py#L399-L407)).

## 5. Each tick: move

`select_next_place` ([core.py L216–246](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/core.py#L216-L246)) works in three steps:

1. **Look up the schedule.** Keep the schedule rows for this time and join them to residents by `schedule_id`. Each resident now has a `current_place_type` (e.g., `morning_act`).
2. **Pick the place.** Unpivot the five place columns (`cell`, `cafeteria`, `morning_act`, `afternoon_act`, `evening_act`) into rows and keep the one whose name matches `current_place_type`. That column's value is `current_place`.
3. **Count.** Update `person_count` and `infected_count` for each place ([population.py L58–97](https://github.com/khanna-lab/radmodel/blob/987311e698adb20693b3d1c1b05edda77a787f90/src/radmodel/population.py#L58-L97)). The exposure step uses these counts.

Example: at 09:00, the schedule says `morning_act`, so a resident with `morning_act = 2002` goes to the gym.

Observed behavior to check:

- The schedule is looked up with `t == tick`, but `t` is in minutes and `tick` counts 15-minute steps (#64).
- A resident whose `current_place_type` has no matching column (`outdoor`) has no row after step 2, so they are absent from that tick (#46).
- `update_counts` uses an inner join, so a place with nobody in it this tick is dropped from `place_data`, and it does not come back when residents return. Checked with a three-place example: after two ticks, `place_data` was empty. (#67)

## 6–8. Expose, progress, log

To be documented after #58, #60, #61 and #64. Current state: exposure is presence-only (`stoe` = 0.9 per tick when anyone infectious is present; binomial rule proposed in #47); progression follows the transition matrix with gamma durations (#58); `_log` still uses the earlier NumPy arrays.

## Worked example

`analysis/run_movement.py` (on `movement-only`) runs steps 1–5 for one day with the minute/tick lookup corrected and writes occupancy by hour, cell occupancy and module mixing. `analysis/run_designs.py` compares module pairing designs (#44).

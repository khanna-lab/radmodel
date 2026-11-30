"""Plot module mixing and reachability from run_designs.py output.

Usage (repo root): uv run --with matplotlib python analysis/plot_designs.py output/designs
"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import polars as pl

D = Path(sys.argv[1])
L = "ABCDEFGHIJ"
TITLES = {"none": "No pairing", "fixed": "Fixed pairs", "rotating": "Round robin (14-day rounds)"}
COLORS = {"none": "#888888", "fixed": "#eb6834", "rotating": "#2a78d6"}

fig, ax = plt.subplots(1, 4, figsize=(15, 3.9), gridspec_kw={"width_ratios": [1, 1, 1, 1.25]})
for a, (k, d) in zip(ax[:3], enumerate(TITLES)):
    m = pl.read_csv(D / f"mixing_{d}.csv").filter(pl.col("kind").is_in(["meal", "act"]))
    X = np.zeros((10, 10))
    for r in m.iter_rows(named=True):
        X[L.index(r["module"]), L.index(r["module_j"])] += r["person_hours"]
    X /= X.sum(1, keepdims=True)
    im = a.imshow(X, cmap="Blues", vmin=0, vmax=0.5)
    a.set_xticks(range(10), list(L), fontsize=7)
    a.set_yticks(range(10), list(L), fontsize=7)
    a.set_xlabel("Other resident's module", fontsize=8)
    a.set_title(f"{'ABC'[k]}. {TITLES[d]}", loc="left", fontsize=9, fontweight="bold")
ax[0].set_ylabel("Module", fontsize=8)
fig.colorbar(im, ax=ax[2], fraction=0.046, label="Share of time")

r = pl.read_csv(D / "reachability.csv")
for d in TITLES:
    x = r.filter(pl.col("design") == d)
    ax[3].step(x["day"], x["modules_reached"], where="post", label=TITLES[d], color=COLORS[d], lw=2)
ax[3].set(ylim=(0, 10.5), xlabel="Day", ylabel="Modules reachable from a module")
ax[3].set_title("D. Reachability via dining and activities", loc="left", fontsize=9, fontweight="bold")
ax[3].legend(fontsize=7, frameon=False, loc="center right")

fig.text(0.01, -0.04, "A-C: share of each module's dining and activity co-location time spent with each "
         "module (rows sum to 1; cells and yard excluded). D: modules reachable through chains of shared "
         "dining or activity places.", fontsize=7)
plt.tight_layout()
plt.savefig(D / "summary.png", dpi=180, bbox_inches="tight")
print(f"Wrote {D / 'summary.png'}")

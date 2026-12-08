# plot_counts.py: daily residents by disease state from a radmodel counts.csv
# Usage: python analysis/plot_counts.py <counts.csv> <out.png>
import sys
import matplotlib.pyplot as plt
import pandas as pd

d = pd.read_csv(sys.argv[1])
d = d[d.tick % 96 == 0]  # one row per day (96 ticks/day)
cols = ["susceptible", "exposed", "presymp", "infected_symp",
        "infected_asymp", "recovered", "hospitalized", "dead"]
ax = d.set_index(d.tick // 96)[cols].plot(figsize=(7, 4))
ax.set(xlabel="Day", ylabel="Residents")
plt.tight_layout()
plt.savefig(sys.argv[2], dpi=200)

import numpy as np
import polars as pl

TICK_DURATION = 15
TICKS_PER_DAY = int(24 * (60 / TICK_DURATION))

SUSCEPTIBLE = np.int32(0)
EXPOSED = np.int32(1)
PRESYMPTOMATIC = np.int32(2)
INFECTED_SYMP = np.int32(3)
INFECTED_ASYMP = np.int32(4)
RECOVERED = np.int32(5)
HOSPITALIZED = np.int32(6)
DEAD = np.int32(7)

STATE_MAP = {
    "S": SUSCEPTIBLE,
    "E": EXPOSED,
    "P": PRESYMPTOMATIC,
    "I_A": INFECTED_ASYMP,
    "I_S": INFECTED_SYMP,
    "R": RECOVERED,
    "H": HOSPITALIZED,
    "D": DEAD,
}

STATE_ENUM = pl.Enum(
    [
        "susceptible",
        "exposed",
        "presymptomatic",
        "infected_asymp",
        "infected_symp",
        "recovered",
        "hospitalized",
        "dead",
    ]
)


def searchsorted2d(a, b):
    # Inputs : a is (m,n) 2D array and b is (m,) 1D array.
    # Finds np.searchsorted(a[i], b[i])) in a vectorized way by
    # scaling/offsetting both inputs and then using searchsorted

    # Get scaling offset and then scale inputs
    s = np.r_[0, (np.maximum(a.max(1) - a.min(1) + 1, b) + 1).cumsum()[:-1]]
    a_scaled = (a + s[:, None]).ravel()
    b_scaled = b + s

    # Use searchsorted on scaled ones and then subtract offsets
    return np.searchsorted(a_scaled, b_scaled) - np.arange(len(s)) * a.shape[1]

# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["scipy==1.18.1"]
# ///
"""Verify the documented 24-hour Texas storage example. Run with uv run."""

from decimal import Decimal
from math import floor

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp


PRICES = (28, 24, 21, 18, 19, 21, 23, 24, 23, 22, 19, 14,
          8, 5, 9, 20, 40, 90, 140, 160, 85, 55, 40, 32)
HOURS = len(PRICES)
POWER_TICKS = 20_000  # 20 MW in 0.001 MW steps, with one hour per step
WEAR = 5  # dollars per discharged MWh
EFFICIENCY = Decimal("0.86")  # 43/50, round trip
# Multiplying stored MWh by 50,000 * sqrt(efficiency) gives an integer
# inventory. A charge tick adds 43 units and a discharge tick uses 50.
CAPACITY = 40 * 50_000 * EFFICIENCY.sqrt()

# Positive values discharge. All quantities are signed power ticks.
PLAN = {3: -18, 7: 15, 12: -20_000, 13: -20_000, 14: -3_132,
        18: 17_094, 19: 20_000}


def verify_published_plan():
    inventory = purchase = sales = wear = 0
    for hour, price in enumerate(PRICES):
        power = PLAN.get(hour, 0)
        charge, discharge = max(-power, 0), max(power, 0)
        assert abs(power) <= POWER_TICKS, f"power limit at hour {hour}"
        inventory += 43 * charge - 50 * discharge
        assert 0 <= inventory <= floor(CAPACITY), f"energy limit at hour {hour}"
        purchase += charge * price
        sales += discharge * price
        wear += discharge * WEAR

    assert inventory == 0, "the example must finish empty"
    # Price is dollars per MWh, so all cash amounts above are in millidollars.
    assert (sales, purchase, wear) == (5_593_520, 288_512, 185_545)
    return sales - purchase - wear


def solve(*, executable):
    # Four variables per hour: charge, discharge, end inventory, charging mode.
    shape = (HOURS, 4)
    objective = np.zeros(shape)
    objective[:, 0] = PRICES
    objective[:, 1] = WEAR - np.array(PRICES)
    upper = np.tile([POWER_TICKS, POWER_TICKS, float(CAPACITY), 1.0], (HOURS, 1))
    integer = np.zeros(shape)
    if executable:
        upper[:, 2] = floor(CAPACITY)
        integer[:, (0, 1, 3)] = 1

    upper[-1, 2] = 0  # terminal inventory, equal to opening inventory
    rows, lower_limits, upper_limits = [], [], []
    for hour in range(HOURS):
        balance = np.zeros(shape)
        balance[hour, :3] = (-43, 50, 1)
        if hour:
            balance[hour - 1, 2] = -1
        charge = np.zeros(shape)
        charge[hour, (0, 3)] = (1, -POWER_TICKS)
        discharge = np.zeros(shape)
        discharge[hour, (1, 3)] = (1, POWER_TICKS)
        rows.extend([balance.ravel(), charge.ravel(), discharge.ravel()])
        lower_limits.extend([0, -np.inf, -np.inf])
        upper_limits.extend([0, 0, POWER_TICKS])

    result = milp(
        objective.ravel(),
        integrality=integer.ravel(),
        bounds=Bounds(0, upper.ravel()),
        constraints=LinearConstraint(rows, lower_limits, upper_limits),
        options={"mip_rel_gap": 0.0},
    )
    if not result.success:
        raise RuntimeError(result.message)
    return result


if __name__ == "__main__":
    replay = verify_published_plan()
    optimum = solve(executable=True)
    assert optimum.mip_gap == 0
    assert abs(-optimum.fun - replay) < 0.001
    assert abs(-optimum.mip_dual_bound - replay) < 0.001
    print(f"Feasible replay and proven optimum: ${replay / 1000:,.3f}")

    relaxation = solve(executable=False)
    print(f"Continuous relaxation upper bound: ${-relaxation.fun / 1000:,.6f}")

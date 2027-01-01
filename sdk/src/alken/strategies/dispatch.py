"""Bounded battery scheduling and flexible-load optimization for miner proposals."""

import numpy as np

from ..scoring import BenchmarkUnavailable, best
from ..scoring.optimizer import private_candidate
from ..simulator import project
from ..simulator.model import asset_model, floor_grid, wire


def _battery(s, prices, generation):
    """Approximate the optimal dispatch on a bounded grid of stored energy states."""
    model = asset_model(s)
    dt = s["interval_minutes"] / 60
    eta, power, wear = float(model.efficiency), float(model.power), float(model.wear)
    capacity = float(model.capacity) * np.sqrt(eta)
    start = float(model.start) * np.sqrt(eta)
    equipment = s["asset"]
    producer = s["template"] == "producer"
    connection = float(equipment["connection_mw"]) if producer else power
    credit = float(equipment.get("production_credit_per_mwh", 0))
    grid = equipment.get("grid_charging", True)
    if not producer:
        generation = np.zeros_like(prices)
    n = len(prices)
    levels = np.unique(np.append(np.linspace(0, capacity, 129), start))
    future = np.empty((n + 1, len(levels)))
    delta = levels - start
    # Deliverable MWh incorporate discharge losses, including in terminal value.
    future[n] = np.minimum(
        delta * prices.max() / eta, delta * min(prices.min(), prices.max() / eta)
    )

    def choices(i, inventory):
        price, output = prices[i], generation[i]
        lo = np.maximum((inventory - capacity) / (eta * dt), -power)
        lo = np.maximum(lo, -output - (connection if grid else 0))
        hi = np.minimum(inventory / dt, min(power, connection))
        restore = (inventory - start) / dt
        restore = np.where(restore < 0, restore / eta, restore)
        controls = np.stack(
            (np.zeros_like(lo), lo, hi, restore, np.full_like(lo, connection - output))
        )
        actions = np.clip(controls, lo, hi)
        dispatch = np.maximum(actions, 0)
        next_level = inventory - dt * (dispatch + eta * np.minimum(actions, 0))
        retained = np.minimum(output, connection - actions)
        if price + credit < 0:
            retained = np.maximum(0, -actions - (connection if grid else 0))
        cash = dt * (price * actions - wear * dispatch + (price + credit) * retained)
        return cash + np.interp(next_level, levels, future[i + 1]), actions

    for i in reversed(range(n)):
        future[i] = choices(i, levels)[0].max(axis=0)
    inventory = start
    requests, shares = [], []
    for i, price in enumerate(prices):
        values, actions = choices(i, inventory)
        action = round(float(actions[np.argmax(values)]), 3)
        requests.append(f"{action:.3f}")
        inventory = np.clip(inventory - dt * (action if action > 0 else eta * action), 0, capacity)
        if producer:
            needed = max(0, -action - (connection if grid else 0))
            share = (
                1 if price + credit >= 0 else min(1, needed / generation[i]) if generation[i] else 0
            )
            shares.append(f"{share:.3f}")
    if producer:
        return project(s, {"battery_mw": requests, "output_share": shares})
    return project(s, {"net_mw": requests})


def schedule(s, prices, generation):
    if s["template"] == "consumer":
        if "target_energy_mwh" in s:
            return private_candidate(s, prices.tolist())
        try:
            return best(s, np.round(prices, 3).tolist(), time_limit=2)
        except BenchmarkUnavailable:
            high = wire(floor_grid(asset_model(s).high))
            return project(s, {"load_mw": [high] * s["intervals"]})
    return _battery(s, prices, generation)

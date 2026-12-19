"""Market-day profiles and forecasts from observations available before commitment."""

import json
import logging
from datetime import date, timedelta

import numpy as np

from ..evaluation import read_series
from ..forecast import aligned
from ..markets.history import editions
from ..rounds import get


def profiles(s, archive, location, kind):
    r = get(s["round"])
    prior = editions(archive, s, r.mechanism, location, kind, r.commit_at)
    result = {}
    peak = 0.0
    for day in sorted(prior, reverse=True)[:30]:
        try:
            rows = json.loads(archive.read(prior[day][1]))
            values = read_series(s, rows, day, generation=kind != "price")
            vector = np.array(aligned(s, rows[0]["interval_start"], values), dtype=float)
            if not np.isfinite(vector).all():
                raise ValueError("nonfinite observation")
        except (ValueError, KeyError, ArithmeticError, TypeError):
            logging.getLogger(__name__).warning("Invalid %s report on %s", kind, day)
            continue
        peak = max(peak, float(max(values)))
        result[date.fromisoformat(day)] = vector
    if kind != "price":
        if peak <= 0:
            return {}
        return {day: values / peak for day, values in result.items()}
    return result


def seasonal(days, prices, target):
    """Robust intraday seasonal shape with a recency-weighted daily level."""
    levels = np.median(prices, axis=1)
    shapes = prices - levels[:, None]
    recent = target.weekday() < 5
    matched = [i for i, d in enumerate(days) if (d.weekday() < 5) == recent]
    typical = np.median(shapes[matched[-8:]] if matched else shapes[-7:], axis=0)
    weekly = [i for i, d in enumerate(days) if d.weekday() == target.weekday()]
    if weekly:
        typical = 0.65 * typical + 0.35 * np.median(shapes[weekly], axis=0)
    level = np.average(levels, weights=[0.75 ** (days[-1] - d).days for d in days])
    return level + 0.75 * typical + 0.25 * shapes[-1]


def _calendar(size, day):
    angle = np.arange(size) * (2 * np.pi / size)
    return np.column_stack(
        [
            np.sin(angle),
            np.cos(angle),
            np.sin(2 * angle),
            np.cos(2 * angle),
            np.sin(3 * angle),
            np.cos(3 * angle),
            np.full(size, day.weekday() >= 5),
        ]
    )


def _features(days, profiles, target, horizon):
    cutoff = target - timedelta(days=horizon)
    past = [i for i, d in enumerate(days) if d <= cutoff]
    if not past:
        return None
    recent = profiles[past[-1]]
    same_type = [i for i in past if (days[i].weekday() < 5) == (target.weekday() < 5)]
    weekly = [i for i in past if days[i].weekday() == target.weekday()]
    median = np.median(profiles[past[-7:]], axis=0)
    return np.column_stack(
        [
            recent,
            np.roll(recent, 1),
            np.roll(recent, -1),
            median,
            np.median(profiles[same_type[-7:]], axis=0) if same_type else median,
            profiles[weekly[-1]] if weekly else median,
            _calendar(recent.size, target),
        ]
    )


def ridge(days, prices, target):
    """Fit a pooled ridge regression using only earlier profiles as predictors."""
    horizon = (target - days[-1]).days
    training = []
    for i, day in enumerate(days):
        features = _features(days[:i], prices[:i], day, horizon)
        if features is not None:
            training.append((features, prices[i]))
    if len(training) < 2:
        x = np.vstack([_calendar(prices.shape[1], day) for day in days])
        y = prices.ravel()
        query = _calendar(prices.shape[1], target)
    else:
        x = np.vstack([features for features, _ in training])
        y = np.concatenate([labels for _, labels in training])
        query = _features(days, prices, target, horizon)
    q1, q3 = np.quantile(y, (0.25, 0.75))
    spread = max(q3 - q1, 1.0)
    y = np.clip(y, q1 - 4 * spread, q3 + 4 * spread)
    center, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-8] = 1
    x = (x - center) / scale
    reg = 0.05 * len(y) * np.eye(x.shape[1])
    weights = np.linalg.solve(x.T @ x + reg, x.T @ (y - y.mean()))
    prediction = y.mean() + ((query - center) / scale) @ weights
    return np.clip(prediction, y.min(), y.max())

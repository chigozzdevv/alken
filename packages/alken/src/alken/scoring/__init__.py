"""Compute feasible hindsight/baseline plans and certified public rankings."""

from .optimizer import BenchmarkUnavailable, baseline, best, map_intervals
from .window import ScenarioResult, contribution, rank, ranking_plan

BENCHMARK_VERSION = "alken/benchmark/exact/1"

__all__ = [
    "BENCHMARK_VERSION",
    "BenchmarkUnavailable",
    "ScenarioResult",
    "baseline",
    "best",
    "contribution",
    "map_intervals",
    "rank",
    "ranking_plan",
]

"""Registered benchmark adapters (`lme2`, plus sample scenarios)."""

from .base import BenchmarkAdapter, get_benchmark, list_benchmarks, register_benchmark
from .lme2 import LongMemEvalV2Adapter

__all__ = [
    "BenchmarkAdapter",
    "LongMemEvalV2Adapter",
    "get_benchmark",
    "list_benchmarks",
    "register_benchmark",
]

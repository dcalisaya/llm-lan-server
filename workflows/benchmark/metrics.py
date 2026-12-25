"""Benchmark metrics collection and reporting."""

import time
from dataclasses import dataclass, field


@dataclass
class BenchmarkResult:
    """Result of a single benchmark task."""
    task_id: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    elapsed_sec: float = 0.0
    passed: bool = False
    error: str | None = None

    @property
    def tokens_per_sec(self) -> float:
        if self.elapsed_sec <= 0:
            return 0.0
        return self.completion_tokens / self.elapsed_sec


@dataclass
class BenchmarkSuite:
    """Aggregated results for a benchmark run."""
    name: str
    model: str
    results: list[BenchmarkResult] = field(default_factory=list)
    start_time: float = field(default_factory=time.time)
    end_time: float = 0.0

    def add(self, result: BenchmarkResult) -> None:
        self.results.append(result)

    def finalize(self) -> None:
        self.end_time = time.time()

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    @property
    def avg_tokens_per_sec(self) -> float:
        rates = [r.tokens_per_sec for r in self.results if r.tokens_per_sec > 0]
        return sum(rates) / len(rates) if rates else 0.0

    @property
    def total_elapsed(self) -> float:
        return self.end_time - self.start_time if self.end_time else 0.0

    def summary(self) -> dict:
        return {
            "suite": self.name,
            "model": self.model,
            "total": self.total,
            "passed": self.passed,
            "pass_rate": f"{self.pass_rate:.1%}",
            "avg_tok_per_sec": f"{self.avg_tokens_per_sec:.1f}",
            "elapsed_sec": f"{self.total_elapsed:.1f}",
        }

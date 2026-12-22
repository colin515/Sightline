import json
from time import perf_counter_ns

from sightline.brain.instant import InstantRouter

router = InstantRouter()


def bench():
    times = []
    for cmd in ["scroll down", "open downloads", "show desktop", "reopen tab", "open history"] * 2000:
        start = perf_counter_ns()
        assert router.match(cmd, "chrome.exe")
        times.append((perf_counter_ns() - start) / 1e6)
    times.sort()
    return dict(n=len(times), median_ms=times[5000], p99_ms=times[9900], max_ms=max(times))


if __name__ == "__main__":
    print(json.dumps(bench()))

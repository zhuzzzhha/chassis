"""Measure request latency and throughput against a running inference server."""

import argparse
import json
import math
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

INPUTS = (
    "Пешеход бежит через дорогу вне перехода справа налево",
    "Автомобиль перестраивается влево перед эго",
    "На автомагистрали автомобиль перестраивается вправо",  # noqa: RUF001
    "Добавь сценарий",
)


def run(url, count, concurrency):
    def send(index):
        payload = json.dumps({"text": INPUTS[index % len(INPUTS)]}, ensure_ascii=False).encode()
        request = Request(url, payload, {"Content-Type": "application/json"})
        start = perf_counter()
        try:
            with urlopen(request, timeout=35) as response:
                code, status = response.status, json.load(response)["status"]
        except HTTPError as error:
            with error:
                code, status = error.code, json.load(error)["status"]
        except (URLError, TimeoutError):
            code, status = 0, "transport_error"
        return perf_counter() - start, code, status

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        results = list(executor.map(send, range(count)))
    elapsed = perf_counter() - start
    latencies = sorted(duration for duration, _, _ in results)
    statuses = Counter(f"{code} {status}" for _, code, status in results)
    return {
        "concurrency": concurrency,
        "requests": count,
        "seconds": round(elapsed, 3),
        "requests_per_second": round(count / elapsed, 2),
        "http_200_per_second": round(sum(code == 200 for _, code, _ in results) / elapsed, 2),
        "p50_ms": round(latencies[math.ceil(0.50 * count) - 1] * 1000, 3),
        "p95_ms": round(latencies[math.ceil(0.95 * count) - 1] * 1000, 3),
        "p99_ms": round(latencies[math.ceil(0.99 * count) - 1] * 1000, 3),
        "max_ms": round(latencies[-1] * 1000, 3),
        "statuses": dict(sorted(statuses.items())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/v1/scenarios")
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--warmup", type=int, default=4)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 4, 16])
    args = parser.parse_args()
    if args.requests < 1 or args.warmup < 0 or min(args.concurrency) < 1:
        parser.error("Use positive request/concurrency counts and a non-negative warmup count.")
    if args.warmup:
        run(args.url, args.warmup, 1)
    for concurrency in args.concurrency:
        print(json.dumps(run(args.url, args.requests, concurrency)), flush=True)


if __name__ == "__main__":
    main()

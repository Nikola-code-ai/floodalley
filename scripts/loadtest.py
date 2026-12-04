"""Tiny async load test for the API (M6): `uv run python scripts/loadtest.py [url] [secs] [conc]`.

Hits the endpoint every map load and assistant answer uses (/api/gauges: Postgres read +
ONNX inference for 15 gauges) with N concurrent clients for T seconds and prints
throughput and latency percentiles. Results are recorded in docs/k8s.md.
"""

from __future__ import annotations

import asyncio
import statistics
import sys
import time

import httpx


async def worker(
    client: httpx.AsyncClient, url: str, until: float, lat: list[float], errs: list[int]
) -> None:
    while time.monotonic() < until:
        t0 = time.perf_counter()
        try:
            r = await client.get(url)
            if r.status_code != 200:
                errs.append(r.status_code)
        except httpx.HTTPError:
            errs.append(-1)
        lat.append((time.perf_counter() - t0) * 1000)


async def main(url: str, seconds: float, conc: int) -> None:
    lat: list[float] = []
    errs: list[int] = []
    async with httpx.AsyncClient(timeout=30) as client:
        until = time.monotonic() + seconds
        await asyncio.gather(*(worker(client, url, until, lat, errs) for _ in range(conc)))
    lat.sort()
    q = statistics.quantiles(lat, n=100)
    print(f"url={url} concurrency={conc} duration={seconds:.0f}s")
    print(f"requests={len(lat)} rps={len(lat) / seconds:.1f} errors={len(errs)}")
    print(f"latency ms: p50={q[49]:.0f} p90={q[89]:.0f} p99={q[98]:.0f} max={lat[-1]:.0f}")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8088/api/gauges"
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 30
    conc = int(sys.argv[3]) if len(sys.argv) > 3 else 16
    asyncio.run(main(url, secs, conc))

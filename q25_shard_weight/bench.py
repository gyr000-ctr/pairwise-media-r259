# -*- coding: utf-8 -*-
"""只打印指标：吞吐与峰值常驻内存。"""
import time
import tracemalloc

import cases
from core import WeightedReducer


def main():
    data = cases.encode(cases.weighted_series(5))
    blocks = cases.blocks(data, 4096)
    total = sum(len(b) for b in blocks)

    tracemalloc.start()
    acc = WeightedReducer()
    for b in blocks:
        acc.push(b)
    wsum, mean, m2 = acc.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    t0 = time.perf_counter()
    acc = WeightedReducer()
    for b in blocks:
        acc.push(b)
    acc.finish()
    dt = time.perf_counter() - t0

    print("weight_sum=%d mean=%.9f m2=%.6f rejected=%d" % (wsum, mean, m2, acc.rejected))
    print("throughput=%.2f MB/s" % ((total / 1048576.0) / dt))
    print("peak=%.1f KiB" % (peak / 1024.0))


if __name__ == "__main__":
    main()

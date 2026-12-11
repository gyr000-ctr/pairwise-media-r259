# -*- coding: utf-8 -*-
"""只打印指标：吞吐与峰值额外内存。"""
import time
import tracemalloc

import cases
from core import SlidingExtrema


def main():
    data = cases.encode(cases.lcg_stream(9))
    blocks = cases.blocks(data, 4096)
    total = sum(len(b) for b in blocks)

    tracemalloc.start()
    ext = SlidingExtrema(256)
    for b in blocks:
        ext.push(b)
    count, lo, hi = ext.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    t0 = time.perf_counter()
    ext = SlidingExtrema(256)
    for b in blocks:
        ext.push(b)
    ext.finish()
    dt = time.perf_counter() - t0

    print("count=%d min=%d max=%d rejected=%d" % (count, lo, hi, ext.rejected))
    print("throughput=%.2f MB/s" % ((total / 1048576.0) / dt))
    print("peak_extra=%.1f KiB" % (peak / 1024.0))


if __name__ == "__main__":
    main()

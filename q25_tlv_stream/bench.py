# -*- coding: utf-8 -*-
"""只打印指标：记录吞吐与峰值额外内存。"""
import time
import tracemalloc

import cases
from core import TlvStream


def main():
    data = cases.big_stream(7, 4 << 20)
    blocks = cases.blocks(data, 4096)
    total = sum(len(b) for b in blocks)

    tracemalloc.start()
    fr = TlvStream()
    for b in blocks:
        part = fr.feed(b)
        del part
    fr.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    t0 = time.perf_counter()
    fr = TlvStream()
    for b in blocks:
        fr.feed(b)
    fr.finish()
    dt = time.perf_counter() - t0

    print("records=%d rejected=%d" % (fr.accepted, fr.rejected))
    print("throughput=%.2f MB/s" % ((total / 1048576.0) / dt))
    print("peak_extra=%.1f KiB" % (peak / 1024.0))


if __name__ == "__main__":
    main()

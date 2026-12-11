# -*- coding: utf-8 -*-
"""只打印指标：合并吞吐与峰值额外内存。"""
import time
import tracemalloc

import cases
from core import GroupMerger


def main():
    stream = cases.groups_series(3)
    batches = cases.cut(stream, 4, 5)
    total = sum(len(b) for b in batches)

    tracemalloc.start()
    merger = GroupMerger()
    for b in batches:
        merger.add_batch(b)
    rows = merger.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()

    t0 = time.perf_counter()
    merger = GroupMerger()
    for b in batches:
        merger.add_batch(b)
    merger.finish()
    dt = time.perf_counter() - t0

    print("groups=%d records=%d rejected=%d"
          % (len(rows), sum(r[1] for r in rows), merger.rejected))
    print("throughput=%.2f MB/s" % ((total / 1048576.0) / dt))
    print("peak_extra=%.1f KiB" % (peak / 1024.0))


if __name__ == "__main__":
    main()

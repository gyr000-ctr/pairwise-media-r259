# -*- coding: utf-8 -*-
"""验收：只断行为（与只读参照一致 / 跨批切分无关 / 非法输入被拒 / 资源与吞吐）。"""
import time
import tracemalloc

import cases
from core import GroupMerger
from core.gold import GroupMerger as GoldMerger


def collect(cls, batches, final=True):
    merger = cls()
    for b in batches:
        merger.add_batch(b)
    rows = merger.finish() if final else merger.merge()
    return rows, merger.rejected


def main():
    seen = 0
    for seed, n, parts in ((71, 20000, 5), (72, 8000, 9), (73, 3000, 1)):
        stream = cases.groups_series(seed, n)
        want, want_rej = collect(GoldMerger, [stream])
        for batches in (cases.blocks(stream, 7), cases.cut(stream, seed, parts),
                        cases.blocks(stream, 4096)):
            got, rej = collect(GroupMerger, batches)
            assert got == want, "seed=%d 下逐组汇总与参照不一致" % seed
            assert rej == want_rej, "seed=%d 下拒绝计数 %d != 参照 %d" % (seed, rej, want_rej)
            assert got == sorted(got), "seed=%d 下组号未升序" % seed
            seen += len(got)

    stream = cases.broken(74)
    want, want_rej = collect(GoldMerger, [stream])
    got, got_rej = collect(GroupMerger, cases.blocks(stream, 3))
    assert got == want, "畸形流下逐组汇总与参照不一致"
    assert got_rej == want_rej and got_rej >= 2, "畸形记录未被拒绝（%d）" % got_rej

    head = cases.entry(7, 100)
    bad = b"\xff" * 10
    tail = cases.entry(7, -5)
    merger = GroupMerger()
    merger.add_batch(head + bad + tail)
    rows = merger.finish()
    assert rows == [(7, 2, 95, -5, 100)], "畸形记录之后的好记录未被计入：%r" % (rows,)
    assert merger.rejected == 1, "畸形记录未被拒绝"

    stream = cases.groups_series(75, 40000, 32)
    merger = GroupMerger()
    merger.add_batch(stream[:len(stream) // 2])
    early = merger.merge()
    assert early, "未结束时 merge() 返回空"
    merger.add_batch(stream[len(stream) // 2:])
    got = merger.finish()
    want, _ = collect(GoldMerger, [stream])
    assert got == want, "分批加入后结果与参照不一致"

    stream = cases.groups_series(76)
    batches = cases.blocks(stream, 4096)
    tracemalloc.start()
    merger = GroupMerger()
    for b in batches:
        merger.add_batch(b)
    rows = merger.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= 256 * 1024, "峰值额外内存 %d 字节超过 256 KB" % peak

    total = sum(len(b) for b in batches)
    t0 = time.perf_counter()
    merger = GroupMerger()
    for b in batches:
        merger.add_batch(b)
    merger.finish()
    dt = time.perf_counter() - t0
    mbs = (total / 1048576.0) / dt
    assert mbs >= 1.0, "吞吐 %.2f MB/s 低于 1 MB/s" % mbs

    print("groups=%d records=%d peak=%.1f KiB throughput=%.2f MB/s rejected=%d"
          % (len(rows), sum(r[1] for r in rows), peak / 1024.0, mbs, merger.rejected))


if __name__ == "__main__":
    main()

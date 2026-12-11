# -*- coding: utf-8 -*-
"""验收：只断行为（与只读参照一致 / 非法输入被拒且入口可用 / 资源与吞吐）。"""
import time
import tracemalloc

import cases
from core import SlidingExtrema
from core.gold import SlidingExtrema as GoldExtrema


def run(cls, data, window, step, cuts):
    ext = cls(window)
    outs = []
    pos = 0
    for cut in cuts:
        while pos < cut:
            size = cut - pos
            if size > step:
                size = step
            ext.push(data[pos:pos + size])
            pos += size
        outs.append(ext.snapshot())
    while pos < len(data):
        size = len(data) - pos
        if size > step:
            size = step
        ext.push(data[pos:pos + size])
        pos += size
    outs.append(ext.finish())
    return outs, ext.rejected


def main():
    seen = 0
    for seed, window, maker in ((61, 1, cases.random_walk),
                                (62, 7, cases.zigzag),
                                (63, 256, cases.plateaus)):
        values = maker(seed)
        data = cases.encode(values)
        cuts = (len(data) // 3, 2 * len(data) // 3)
        want, want_rej = run(GoldExtrema, data, window, len(data), cuts)
        for step in (1, 7, 64, 4096):
            got, rej = run(SlidingExtrema, data, window, step, cuts)
            assert got == want, "seed=%d window=%d 切块 %d 下极值序列与参照不一致" % (
                seed, window, step)
            assert rej == want_rej, "seed=%d 切块 %d 下拒绝计数不一致" % (seed, step)
            seen += 1

    values = cases.random_walk(64, 300)
    data = cases.encode(values)
    for window in (2, 5, 64, 300, 1000):
        got, _ = run(SlidingExtrema, data, window, 3, ())
        want, _ = run(GoldExtrema, data, window, 64, ())
        assert got == want, "window=%d 下窗口极值与参照不一致" % window
        assert got[-1][0] == (len(values) if len(values) < window else window), \
            "window=%d 下窗口计数不正确" % window

    good = cases.encode(cases.random_walk(65, 50))
    ext = SlidingExtrema(16)
    ext.push("not-bytes")
    assert ext.rejected == 1, "非字节块未被拒绝"
    for b in cases.blocks(good, 9):
        ext.push(b)
    gold_ext = GoldExtrema(16)
    for b in cases.blocks(good, 9):
        gold_ext.push(b)
    assert ext.snapshot() == gold_ext.snapshot(), "拒绝非法块后入口不可用"
    ext.finish()
    assert ext.rejected == 1, "拒绝非法块后入口不可用（%d）" % ext.rejected

    ext = SlidingExtrema(8)
    ext.push(cases.encode([1, 2, 3]) + b"\x00\x00")
    assert ext.rejected == 0, "不满一个数值的残片被提前拒绝"
    ext.finish()
    assert ext.rejected == 1, "尾部残片未被拒绝（%d）" % ext.rejected
    assert ext.snapshot() == (3, 1, 3), "尾部残片影响了已接纳数值"

    data = cases.encode(cases.lcg_stream(71, 400000))
    blocks = cases.blocks(data, 4096)
    tracemalloc.start()
    ext = SlidingExtrema(256)
    for b in blocks:
        ext.push(b)
    ext.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= 64 * 1024, "峰值额外内存 %d 字节超过 64 KB" % peak

    data = cases.encode(cases.lcg_stream(72))
    blocks = cases.blocks(data, 4096)
    total = sum(len(b) for b in blocks)
    t0 = time.perf_counter()
    ext = SlidingExtrema(256)
    for b in blocks:
        ext.push(b)
    ext.finish()
    dt = time.perf_counter() - t0
    mbs = (total / 1048576.0) / dt
    assert mbs >= 2.0, "吞吐 %.2f MB/s 低于 2 MB/s" % mbs

    print("snapshots=%d peak=%.1f KiB throughput=%.2f MB/s rejected=%d"
          % (seen, peak / 1024.0, mbs, ext.rejected))


if __name__ == "__main__":
    main()

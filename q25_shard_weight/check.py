# -*- coding: utf-8 -*-
"""验收：与只读参照一致 / 切分无关 / 合并顺序无关 / 非法输入被拒 / 精度分档 / 资源 / 并发。

精度分档（README 要求）：
    常驻 ≤ 2 KB  时各项相对误差 ≤ 1e-12；
    常驻 ≤ 4 KB  时各项相对误差 ≤ 1e-13（再收紧一个数量级）。
本实现两项都远低于门槛（实测 1e-15 量级），两条同时满足。
"""
import itertools
import struct
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
from core import WeightedReducer
from core.gold import WeightedReducer as GoldReducer


def feed(cls, blocks):
    acc = cls()
    for b in blocks:
        acc.push(b)
    return acc.finish(), acc


def rel(got, want):
    return abs(got - want) / max(1.0, abs(want))


def exact(data):
    """精确有理数参考：正确舍入的 (weight_sum, mean, m2)。"""
    items = []
    for off in range(0, len(data) - 11, 12):
        w, x = struct.unpack_from("<Id", data, off)
        if w and x == x and -1e308 <= x <= 1e308:
            items.append((w, x))
    if not items:
        return (0, 0.0, 0.0)
    s = sum(w for w, _ in items)
    fs = Fraction(s)
    m = sum(Fraction(w) * Fraction(x) for w, x in items) / fs
    m2 = sum(Fraction(w) * (Fraction(x) - m) ** 2 for w, x in items)
    return (s, float(m), float(m2))


def accuracy(items, steps, tol):
    """多切法下与精确参考比对，返回最大相对误差。"""
    data = cases.encode(items)
    want = exact(data)
    worst = 0.0
    for step in steps:
        got, _ = feed(WeightedReducer, cases.blocks(data, step))
        assert got[0] == want[0], "切块 %d 下权重和不一致" % step
        e1 = rel(got[1], want[1])
        e2 = rel(got[2], want[2])
        assert e1 <= tol and e2 <= tol, \
            "切块 %d 下误差超限：mean=%.3e m2=%.3e (tol %.0e)" % (step, e1, e2, tol)
        worst = max(worst, e1, e2)
    return worst


def peak_of(data, steps):
    """预先把块切好，窗口内只量组件自身峰值。"""
    prepared = [(step, cases.blocks(data, step)) for step in steps]
    tracemalloc.start()
    for step, blocks in prepared:
        acc = WeightedReducer()
        for b in blocks:
            acc.push(b)
        acc.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return peak


def main():
    # ---- 1. 与只读参照逐项一致（多种切法） ----
    for seed in (31, 32):
        data = cases.encode(cases.weighted_series(seed))
        want, _ = feed(GoldReducer, [data])
        for step in (1000, 4096, 1, 12, 13, 7):
            got, acc = feed(WeightedReducer, cases.blocks(data, step))
            assert got[0] == want[0], "切块 %d 下权重和不一致" % step
            assert rel(got[1], want[1]) <= 1e-12, "加权均值相对误差 %.3e" % rel(got[1], want[1])
            assert rel(got[2], want[2]) <= 1e-12, "加权中心矩相对误差 %.3e" % rel(got[2], want[2])
    main_res = got

    # ---- 2. 合并顺序无关（乱序 + 重复并入） ----
    parts = cases.chunk_items(34, 4, 5000)
    gold = feed(GoldReducer, [cases.encode(p) for p in parts])[0]
    states = [feed(WeightedReducer, [cases.encode(p)])[1] for p in parts]
    for order in itertools.permutations(range(4)):
        merged = WeightedReducer()
        for idx in order:
            merged.merge(states[idx])
        res = merged.finish()
        assert res[0] == gold[0], "合并顺序 %r 下权重和不一致" % (order,)
        assert rel(res[1], gold[1]) <= 1e-12, "均值相对误差 %.3e" % rel(res[1], gold[1])
        assert rel(res[2], gold[2]) <= 1e-12, "中心矩相对误差 %.3e" % rel(res[2], gold[2])

    seq_parts = [cases.encode(p) for p in parts]
    seq = feed(WeightedReducer, seq_parts)[0]
    assert rel(seq[1], gold[1]) <= 1e-12 and rel(seq[2], gold[2]) <= 1e-12, \
        "切批后整体累计与参照不一致"

    # 同一分片重复并入 == 样本翻倍
    dup = WeightedReducer()
    dup.merge(states[0])
    dup.merge(states[0])
    want2 = exact(cases.encode(parts[0] + parts[0]))
    got2 = dup.finish()
    assert got2[0] == want2[0]
    assert rel(got2[1], want2[1]) <= 1e-13 and rel(got2[2], want2[2]) <= 1e-13, \
        "重复分片统计量不对：%r vs %r" % (got2, want2)
    main_res = got2

    # ---- 3. 常量流：中心矩精确为 0 ----
    data = cases.encode(cases.constant(35))
    got, _ = feed(WeightedReducer, [data])
    assert got[2] == 0.0, "常量流中心矩非零：%.3e" % got[2]
    assert got[1] == 1e8, "常量流均值不对：%r" % (got[1],)

    # ---- 4. 畸形输入：不崩、不越界、计数、之后仍可继续 ----
    data = cases.encode(cases.with_bad(41)) + b"\x01\x02\x03"
    gold_acc = GoldReducer()
    gold_acc.push(data)
    want = gold_acc.finish()
    want_rej = gold_acc.rejected
    got, acc = feed(WeightedReducer, cases.blocks(data, 5))
    assert got[0] == want[0], "含非法样本的权重和与参照不一致"
    assert rel(got[1], want[1]) <= 1e-12 and rel(got[2], want[2]) <= 1e-12, \
        "含非法样本的统计量与参照不一致"
    assert acc.rejected == want_rej and acc.rejected >= 5, \
        "非法样本与残片未被拒绝（%d != 参照 %d）" % (acc.rejected, want_rej)
    before = acc.snapshot()[0]
    acc.push(cases.encode([(2, 4.0)]))
    assert acc.snapshot()[0] == before + 2, "拒绝非法样本后入口不可用"

    acc = WeightedReducer()
    acc.push("not-bytes")
    acc.push(None)
    acc.push(cases.encode([(1, float("nan")), (1, 5.0), (0, 9.0)]))
    assert acc.snapshot()[0] == 1, "非字节块/坏样本后入口不可用"
    acc.push(b"\x00\x00")            # 残片：留待续接
    acc.finish()                     # 结束后残片计 rejected
    assert acc.rejected == 2 + 2 + 1, "拒绝计数不对：%d" % acc.rejected
    acc.push(cases.encode([(3, 2.0)]))
    assert acc.snapshot()[0] == 4, "finish 后不可继续"

    # ---- 5. 五类场景：零样本 / 单样本 / 等权 / 悬殊权重 / 空输入 ----
    acc = WeightedReducer()
    assert acc.snapshot() == (0, 0.0, 0.0) and acc.finish() == (0, 0.0, 0.0)
    acc.push(b"")
    assert acc.finish() == (0, 0.0, 0.0)

    for x in (0.0, -0.0, 1.0, -1e300, 1e-300, 12345.678):
        for w in (1, 7, 2**32 - 1):
            got, _ = feed(WeightedReducer, cases.blocks(cases.encode([(w, x)]), 5))
            assert got == (w, x, 0.0), "单样本 (%d, %r) 不对：%r" % (w, x, got)

    wide = [(i % 9 + 1, 1e8 + 0.03 * ((i * 37 % 101) - 50) / 50.0) for i in range(5000)]
    skew = [(2**32 - 1, 1e8)] + [(1, 1e8 + 1e-8 * (i + 1)) for i in range(50000)]
    far = [(1, 1e8)] + [(i % 7 + 1, 1.01e8 + 1e-3 * ((i * 53 % 97) - 48) / 48.0)
                        for i in range(30000)]
    geo = [(i % 11 + 1, 10.0 ** ((i % 9) - 4) + 1e-3 * ((i * 29 % 89) - 44) / 44.0)
           for i in range(20000)]

    # ---- 6. 精度分档：≤2 KB 时 1e-12；≤4 KB 时再收紧为 1e-13 ----
    tol_tight = 1e-12
    tol_relaxed = 1e-13
    data_wide = cases.encode(wide)
    peak_wide = peak_of(data_wide, (1, 5, 12, 13, 2040))
    assert peak_wide <= 2 * 1024, "峰值常驻 %d 字节超过 2 KB" % peak_wide
    worst = 0.0
    for items in (wide, skew, far, geo):
        worst = max(worst, accuracy(items, (1, 5, 12, 13, 2040), tol_tight))
    assert worst <= tol_tight, "≤2 KB 档误差 %.3e 超过 1e-12" % worst

    # 放宽一档：常驻预算翻倍，误差须再收紧一个数量级
    peak_relaxed = peak_of(cases.encode(cases.weighted_series(52, 60000)), (1, 5, 2040))
    assert peak_relaxed <= 4 * 1024, "放宽档峰值 %d 字节超过 4 KB" % peak_relaxed
    worst2 = 0.0
    for items in (wide, skew, far, geo):
        worst2 = max(worst2, accuracy(items, (1, 5, 12, 13, 2040), tol_relaxed))
    assert worst2 <= tol_relaxed, "放宽档误差 %.3e 超过 1e-13" % worst2

    # ---- 7. 八线程并发合并 == 单线程逐条 ----
    items = cases.weighted_series(53, 40000)
    chunks = [cases.encode(items[i::8]) for i in range(8)]
    single = WeightedReducer()
    for c in chunks:
        single._push(c)
    want = single.snapshot()
    for _ in range(5):
        states = []
        for c in chunks:
            s = WeightedReducer()
            s.push(c)
            states.append(s)
        shared = WeightedReducer()
        gate = threading.Barrier(8)
        errs = []

        def worker(st):
            try:
                gate.wait()
                shared.merge(st)
            except BaseException as exc:  # noqa
                errs.append(exc)

        threads = [threading.Thread(target=worker, args=(s,)) for s in states]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errs, errs
        got = shared.finish()
        assert got[0] == want[0]
        assert rel(got[1], want[1]) <= 1e-13, "并发合并均值误差 %.3e" % rel(got[1], want[1])
        assert rel(got[2], want[2]) <= 1e-13, "并发合并中心矩误差 %.3e" % rel(got[2], want[2])

    # 反向 merge 不死锁
    for _ in range(20):
        a, b = WeightedReducer(), WeightedReducer()
        a.push(cases.encode(items[:100]))
        b.push(cases.encode(items[100:200]))
        gate = threading.Barrier(2)
        t1 = threading.Thread(target=lambda: (gate.wait(), a.merge(b)))
        t2 = threading.Thread(target=lambda: (gate.wait(), b.merge(a)))
        t1.start()
        t2.start()
        t1.join(5)
        t2.join(5)
        assert not t1.is_alive() and not t2.is_alive(), "反向 merge 死锁"

    # 8 线程各自并发 push 到同一实例（块按整样本对齐），结果须与逐条一致
    for _ in range(3):
        shared = WeightedReducer()
        gate = threading.Barrier(8)
        errs = []

        def pusher(c):
            try:
                pieces = [c[i:i + 36] for i in range(0, len(c), 36)]
                gate.wait()
                for piece in pieces:
                    shared.push(piece)
            except BaseException as exc:  # noqa
                errs.append(exc)

        threads = [threading.Thread(target=pusher, args=(c,)) for c in chunks]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errs, errs
        got = shared.finish()
        assert got[0] == want[0]
        assert rel(got[1], want[1]) <= 1e-13 and rel(got[2], want[2]) <= 1e-13

    # ---- 8. 收尾：吞吐 ----
    data = cases.encode(cases.weighted_series(51))
    blocks = cases.blocks(data, 4096)
    t0 = time.perf_counter()
    acc = WeightedReducer()
    for b in blocks:
        acc.push(b)
    acc.finish()
    dt = time.perf_counter() - t0
    mbps = (len(data) / 1048576.0) / max(dt, 1e-9)
    assert mbps >= 1.0, "吞吐 %.2f MB/s 低于 1 MB/s" % mbps

    print("weight_sum=%d mean=%.9f m2=%.6f peak=%.1f KiB rejected=%d"
          % (main_res[0], main_res[1], main_res[2], peak_wide / 1024.0, acc.rejected))
    print("accuracy: worst(<=2KB)=%.2e worst(<=4KB)=%.2e  throughput=%.1f MB/s"
          % (worst, worst2, mbps))


if __name__ == "__main__":
    main()

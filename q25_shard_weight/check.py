# -*- coding: utf-8 -*-
"""验收：只断行为（与只读参照一致 / 合并顺序无关 / 非法输入被拒 / 资源）。"""
import itertools
import tracemalloc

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


def main():
    for seed in (31, 32):
        data = cases.encode(cases.weighted_series(seed))
        want, _ = feed(GoldReducer, [data])
        for step in (1000, 4096):
            got, acc = feed(WeightedReducer, cases.blocks(data, step))
            assert got[0] == want[0], "权重和不一致"
            assert rel(got[1], want[1]) <= 1e-12, "加权均值相对误差 %.3e" % rel(got[1], want[1])
            assert rel(got[2], want[2]) <= 1e-12, "加权中心矩相对误差 %.3e" % rel(got[2], want[2])
    main_res = got

    data = cases.encode(cases.weighted_series(33, 3000))
    want, _ = feed(GoldReducer, [data])
    for step in (1, 5, 11, 12, 13):
        got, acc = feed(WeightedReducer, cases.blocks(data, step))
        assert got[0] == want[0], "切块 %d 下权重和不一致" % step
        assert rel(got[1], want[1]) <= 1e-12, "切块 %d 下加权均值相对误差 %.3e" % (
            step, rel(got[1], want[1]))
        assert rel(got[2], want[2]) <= 1e-12, "切块 %d 下加权中心矩相对误差 %.3e" % (
            step, rel(got[2], want[2]))

    parts = cases.chunk_items(34, 4, 5000)
    gold = feed(GoldReducer, [cases.encode(p) for p in parts])[0]
    states = [feed(WeightedReducer, [cases.encode(p)])[1] for p in parts]
    for order in list(itertools.permutations(range(4)))[:6]:
        merged = WeightedReducer()
        for idx in order:
            merged.merge(states[idx])
        res = merged.finish()
        assert res[0] == gold[0], "合并顺序 %r 下权重和不一致" % (order,)
        assert rel(res[1], gold[1]) <= 1e-12, "合并顺序 %r 下均值相对误差 %.3e" % (
            order, rel(res[1], gold[1]))
        assert rel(res[2], gold[2]) <= 1e-12, "合并顺序 %r 下中心矩相对误差 %.3e" % (
            order, rel(res[2], gold[2]))

    seq_parts = [cases.encode(p) for p in parts]
    seq = feed(WeightedReducer, seq_parts)[0]
    assert rel(seq[1], gold[1]) <= 1e-12 and rel(seq[2], gold[2]) <= 1e-12, \
        "切批后整体累计与参照不一致"

    data = cases.encode(cases.constant(35))
    want, _ = feed(GoldReducer, [data])
    got, acc = feed(WeightedReducer, [data])
    assert got[0] == want[0], "常量流权重和与参照不一致"
    assert rel(got[1], want[1]) <= 1e-12, "常量流加权均值与参照不一致"
    assert got[2] <= 1e-12, "常量流中心矩非零：%.3e" % got[2]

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

    data = cases.encode(cases.weighted_series(51))
    blocks = cases.blocks(data, 2040)
    tracemalloc.start()
    acc = WeightedReducer()
    for b in blocks:
        acc.push(b)
    acc.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= 2 * 1024, "峰值常驻内存 %d 字节超过 2 KB" % peak

    print("weight_sum=%d mean=%.9f m2=%.6f peak=%.1f KiB rejected=%d"
          % (main_res[0], main_res[1], main_res[2], peak / 1024.0, acc.rejected))


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""补充验收：五类语料、四类畸形、切分方式、并发一致性与放宽常驻下的吞吐。

改动核心后请跑：python3 verify.py
"""
import random
import sys
import threading
import time
import tracemalloc

import cases
from core import GroupMerger
from core.gold import GroupMerger as Gold


def run(cls, batches, finish=True):
    m = cls()
    for b in batches:
        m.add_batch(b)
    rows = m.finish() if finish else m.merge()
    return rows, m.rejected


def compare(streams, tag):
    """对多种切分方式逐一与参照比对。"""
    want, wj = run(Gold, [streams])
    variants = [
        ("whole", [streams]),
        ("byte", cases.blocks(streams, 1)),
        ("b2", cases.blocks(streams, 2)),
        ("b7", cases.blocks(streams, 7)),
        ("b4096", cases.blocks(streams, 4096)),
    ]
    if streams:
        variants += [("cut3", cases.cut(streams, 5, 3)),
                     ("cut8", cases.cut(streams, 9, 8))]
    for name, bs in variants:
        got, rj = run(GroupMerger, bs)
        assert got == want, "%s/%s 汇总不一致" % (tag, name)
        assert rj == wj, "%s/%s 拒绝计数 %d != %d" % (tag, name, rj, wj)
    return want, wj


def zigzag(v):
    return (int(v) << 1) if v >= 0 else ((-int(v)) << 1) - 1


def varint(v):
    out = bytearray()
    v = int(v)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def entry(g, x):
    return varint(zigzag(g)) + varint(zigzag(x))


def varint_raw(u):
    """把无符号值按 7 位一组编码（不截断；可超过 10 组）。"""
    out = bytearray()
    while True:
        b = u & 0x7F
        u >>= 7
        if u:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def rand_split(data, rng, maxpart=8):
    """把 data 切成互不重叠、无遗漏的随机长度批次（允许空批次）。"""
    out = []
    i = 0
    while i < len(data):
        k = rng.randrange(0, maxpart + 1)
        out.append(data[i:i + k])
        i += k
    return out


def main():
    # ---- 5 类必须正确的语料 ------------------------------------------------
    # 1) 单组记录
    one = b"".join(entry(42, i) for i in range(500))
    assert compare(one, "single-group")[0][0][1] == 500
    # 2) 多组交错
    inter = bytearray()
    for i in range(2000):
        inter += entry(i % 7, i)
    assert len(compare(bytes(inter), "interleaved")[0]) == 7
    # 3) 负数与极值
    vals = [-(1 << 63), (1 << 63) - 1, -1, 0, 1, -(1 << 62), (1 << 62)]
    groups = [-(1 << 63), (1 << 63) - 1, -1, 0, 3]
    ext = b"".join(entry(g, v) for g in groups for v in vals)
    rows, _ = compare(ext, "extremes")
    assert rows and rows[0][1] == len(vals)
    assert rows[0][2] == sum(vals)
    assert rows[0][3] == -(1 << 63) and rows[0][4] == (1 << 63) - 1
    assert [r[0] for r in rows] == sorted(groups)
    # 4) 空批次（混在中间/开头/结尾）
    base = b"".join(entry(1, i) for i in range(50))
    mid = cases.blocks(base, 5)
    m = GroupMerger()
    m.add_batch(b"")
    for b in [b""] + mid + [b"", b""]:
        m.add_batch(b)
    assert m.finish() == run(Gold, [base])[0], "空批次改变了结果"
    # 5) 超长记录与空输入
    longrec = bytes([0xFF] * 9 + [0x01]) + bytes([0x80] * 9 + [0x01])  # 合法 10 字节组号
    assert (longrec[9] >> 7) == 0
    swap = bytes([0x80] * 9 + [0x01])
    rows, rej = compare(longrec + swap + base, "long-record")
    assert rej == 1, "超长记录应被拒绝：%d" % rej
    assert compare(b"", "empty") == ([], 0)

    # ---- 4 类畸形：不崩、不越界、之后可继续 --------------------------------
    good = entry(5, 7)
    bad_heads = {
        # 组数超限：11 字节续位整数
        "group-11-groups": b"\x80" * 10 + b"\x01",
        "group-2^64": varint_raw(1 << 64),
        # 数值超出 64 位：第 10 组取 2
        "value-overflow": entry(1, 0)[:1] + b"\x80" * 9 + b"\x02",
        "group-overflow": b"\x80" * 9 + b"\x02",
    }
    for name, bad in bad_heads.items():
        for bs in ([bad + good], cases.blocks(bad + good, 1),
                   cases.blocks(bad + good, 2)):
            got, rej = run(GroupMerger, bs)
            assert got == run(Gold, [bad + good])[0], "%s 后的好记录被带偏" % name
            assert rej >= 1 and rej == run(Gold, [bad + good])[1], name
    # 跨批截断 / 流尾残缺：不崩不计好，只计拒绝
    trunc, wj = run(Gold, [base[:-1]])
    for bs in ([base[:-1]], cases.blocks(base[:-1], 1), cases.blocks(base[:-1], 3)):
        got, rej = run(GroupMerger, bs)
        assert got == trunc and rej == wj == 1, ("tail-truncated", rej, wj)
    m = GroupMerger()
    m.add_batch(base[:-2])
    m.merge()
    m.add_batch(base[-2:])
    assert m.finish() == run(Gold, [base])[0] and m.rejected == 0

    # ---- 随机对拍（含随机字节注入） --------------------------------------
    rng = random.Random(20261212)
    for _ in range(300):
        buf = bytearray()
        for _ in range(rng.randrange(0, 60)):
            r = rng.random()
            if r < 0.15:
                buf += bytes(rng.randrange(0, 256) for _ in range(rng.randrange(0, 12)))
            else:
                buf += entry(rng.randrange(-(1 << 63), 1 << 63),
                             rng.randrange(-(1 << 63), 1 << 63))
        s = bytes(buf)
        want, wj = run(Gold, [s])
        for bs in (cases.blocks(s, 1), cases.blocks(s, 5),
                   rand_split(s, rng), rand_split(s, rng, 40)):
            got, rej = run(GroupMerger, bs)
            assert (got, rej) == (want, wj), ("random", len(s))
        # 乱序重放：批次顺序打乱后，结果须与参照对同一乱序输入的结果一致
        order = [b for b in rand_split(s, rng) if b]
        shuffled = list(order)
        rng.shuffle(shuffled)
        assert (run(GroupMerger, shuffled)[0] == run(Gold, shuffled)[0]), ("reorder", len(s))

    # ---- 八线程并发：结果与单线程逐条一致 --------------------------------
    stream = cases.groups_series(77, 30000)
    want = run(Gold, [stream])[0]
    results = [None] * 8
    errors = []

    def worker(t):
        try:
            # 每线程自持实例，按自己的随机切分处理同一段流。
            m = GroupMerger()
            for b in rand_split(stream, random.Random(t), 500):
                m.add_batch(b)
            if m.finish() != want:
                errors.append("线程 %d 结果与单线程不一致" % t)
            # 同一份数据乱序重放：与参照对同一乱序批次的结果一致
            order = [b for b in cases.blocks(stream, 97)]
            random.Random(t).shuffle(order)
            m2 = GroupMerger()
            for b in order:
                m2.add_batch(b)
            if m2.finish() != run(Gold, order)[0]:
                errors.append("线程 %d 乱序重放结果不一致" % t)
        except Exception as exc:  # noqa: BLE001
            errors.append("线程 %d: %r" % (t, exc))

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors, errors

    # 记录对齐的八分片并发处理，再按键归并，应等于整段逐条处理
    recs = [entry(rng.randrange(0, 9), rng.randrange(-(1 << 40), 1 << 40))
            for _ in range(20000)]
    want_recs = run(Gold, [b"".join(recs)])[0]
    shards = [b"".join(recs[k::8]) for k in range(8)]
    out = [None] * 8

    def shard_worker(k):
        try:
            m = GroupMerger()
            for b in rand_split(shards[k], random.Random(100 + k), 64):
                m.add_batch(b)
            out[k] = m.finish()
        except Exception as exc:  # noqa: BLE001
            errors.append("分片 %d: %r" % (k, exc))

    threads = [threading.Thread(target=shard_worker, args=(k,)) for k in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert not errors, errors
    merged = {}
    for rows in out:
        for g, c, s, lo, hi in rows:
            cur = merged.get(g)
            if cur is None:
                merged[g] = [c, s, lo, hi]
            else:
                cur[0] += c
                cur[1] += s
                cur[2] = min(cur[2], lo)
                cur[3] = max(cur[3], hi)
    combined = [(g, *merged[g]) for g in sorted(merged)]
    assert combined == want_recs, "八线程分片合并与单线程不一致"

    # ---- 指标：常规与放宽一倍常驻 -----------------------------------------
    stream = cases.groups_series(78)
    batches = cases.blocks(stream, 4096)
    total = len(stream)

    def peak_of(bs):
        tracemalloc.start()
        m = GroupMerger()
        for b in bs:
            m.add_batch(b)
        rows = m.finish()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        return rows, peak

    def rate_of(bs):
        best = 0.0
        for _ in range(3):
            t0 = time.perf_counter()
            m = GroupMerger()
            for b in bs:
                m.add_batch(b)
            m.finish()
            dt = time.perf_counter() - t0
            best = max(best, sum(len(b) for b in bs) / 1048576.0 / dt)
        return best

    rows, peak = peak_of(batches)
    mbs = rate_of(batches)
    assert peak <= 256 * 1024, "峰值额外内存 %d B 超过 256 KB" % peak
    assert mbs >= 1.0, "吞吐 %.2f MB/s 低于 1 MB/s" % mbs
    print("baseline : peak=%.1f KiB throughput=%.2f MB/s" % (peak / 1024, mbs))

    # 放宽一倍常驻（512 KB）：批更大、记录更多时吞吐须明显高于 3 MB/s。
    stream2 = cases.groups_series(79, n=600000, k=64)
    big = cases.blocks(stream2, 65536)
    rows2, peak2 = peak_of(big)
    mbs2 = rate_of(big)
    assert rows2 == run(Gold, [stream2])[0]
    assert peak2 <= 512 * 1024 and mbs2 >= 3.0, (
        "放宽常驻后 peak=%.1f KiB throughput=%.2f MB/s 未达标"
        % (peak2 / 1024, mbs2))
    print("relaxed  : peak=%.1f KiB throughput=%.2f MB/s" % (peak2 / 1024, mbs2))

    print("verify ok: groups=%d records=%d rejected=%d"
          % (len(rows), sum(r[1] for r in rows), 0))


if __name__ == "__main__":
    sys.exit(main())

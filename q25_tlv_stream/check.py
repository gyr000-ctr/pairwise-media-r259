# -*- coding: utf-8 -*-
"""验收：只断行为（与只读参照一致 / 非法输入被拒且入口可用 / 资源与吞吐）。"""
import time
import tracemalloc

import cases
from core import TlvStream
from core.gold import TlvStream as GoldStream


def run(cls, data, sizes, max_payload=4096):
    obj = cls(max_payload)
    out = []
    pos = 0
    for k in sizes:
        out.extend(obj.feed(data[pos:pos + k]))
        pos += k
    out.extend(obj.finish())
    return out, obj.rejected


def main():
    seen = 0
    for seed, max_payload in ((11, 4096), (12, 64), (13, 4096)):
        data = cases.make_stream(seed, 80, 13, 300)
        want, want_rej = run(GoldStream, data, [len(data)], max_payload)
        for step in (1, 3, 97, 4096):
            got, rej = run(TlvStream, data, cases.sizes_for(len(data), step), max_payload)
            assert got == want, "切块 %d / 上限 %d 下记录与参照不一致" % (step, max_payload)
            assert rej == want_rej, "切块 %d 下拒绝计数 %d != 参照 %d" % (step, rej, want_rej)
            seen += len(got)

    data = cases.big_stream(21, 4 << 20)
    blocks = cases.blocks(data, 4096)
    total = sum(len(b) for b in blocks)
    del data

    tracemalloc.start()
    fr = TlvStream(4096)
    for b in blocks:
        part = fr.feed(b)
        del part
    fr.finish()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak <= 48 * 1024, "峰值额外内存 %d 字节超过 48 KB" % peak

    t0 = time.perf_counter()
    fr = TlvStream(4096)
    for b in blocks:
        fr.feed(b)
    fr.finish()
    dt = time.perf_counter() - t0
    mbs = (total / 1048576.0) / dt
    assert mbs >= 12.0, "吞吐 %.2f MB/s 低于 12 MB/s" % mbs

    payload = b"\x07\x08\x09"
    good = cases.record(0x21, payload)
    bad = cases.overlong_length(0x11)
    fr = TlvStream()
    got = fr.feed(b"zz" + bad + good)
    assert [p for _, p in got] == [payload], "畸形记录之后的好记录未被接纳"
    assert fr.rejected >= 1, "畸形记录未被拒绝"
    got = fr.feed(good)
    assert [p for _, p in got] == [payload], "拒绝畸形记录后入口不可用"

    fr = TlvStream(32)
    got = fr.feed(cases.oversize_length(0x33) + good)
    assert [p for _, p in got] == [payload], "超长记录之后的好记录未被接纳"
    assert fr.rejected == 1, "超长记录未被拒绝"

    fr = TlvStream()
    assert fr.feed(good[:-1]) == [], "残缺记录不该被接纳"
    fr.finish()
    assert fr.rejected == 1, "尾部残缺记录未被拒绝"

    print("records=%d rejected=%d peak=%.1f KiB throughput=%.1f MB/s"
          % (seen, fr.rejected, peak / 1024.0, mbs))


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""种子语料：带组号的变长编码记录流。"""
import random


def zigzag(value):
    v = int(value)
    if v >= 0:
        return v << 1
    return ((-v) << 1) - 1


def varint(value):
    out = bytearray()
    v = int(value)
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def entry(group, value):
    return varint(zigzag(group)) + varint(zigzag(value))


def groups_series(seed, n=150000, k=64, group_span=1 << 32, value_span=1 << 31):
    rng = random.Random(seed)
    keys = [rng.randrange(-group_span, group_span) for _ in range(k)]
    out = bytearray()
    for _ in range(n):
        out += entry(rng.choice(keys), rng.randrange(-value_span, value_span))
    return bytes(out)


def cut(data, seed, parts=5):
    rng = random.Random(seed)
    if parts <= 1:
        return [data]
    marks = sorted(rng.randrange(0, len(data)) for _ in range(parts - 1))
    out = []
    last = 0
    for m in marks:
        out.append(data[last:m])
        last = m
    out.append(data[last:])
    return out


def broken(seed):
    rng = random.Random(seed)
    head = bytearray()
    for _ in range(300):
        head += entry(rng.randrange(0, 90), rng.randrange(-1000, 1000))
    bad = b"\xff" * 10
    tail = bytearray()
    for _ in range(120):
        tail += entry(rng.randrange(0, 90), rng.randrange(-1000, 1000))
    return bytes(head) + bad + bytes(tail) + b"\x80\x80"


def blocks(data, size):
    return [data[i:i + size] for i in range(0, len(data), size)]

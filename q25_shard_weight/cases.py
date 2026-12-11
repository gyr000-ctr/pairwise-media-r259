# -*- coding: utf-8 -*-
"""种子语料：被任意字节边界切开的小端加权样本流。"""
import random
import struct


def encode(items):
    out = bytearray()
    for w, x in items:
        out += struct.pack("<Id", int(w), float(x))
    return bytes(out)


def weighted_series(seed, n=150000):
    rng = random.Random(seed)
    base = 1e8
    out = []
    for _ in range(n):
        out.append((rng.randrange(1, 10), base + 0.03 * rng.gauss(0.0, 1.0)))
    return out


def chunk_items(seed, parts=4, n=20000):
    items = weighted_series(seed, n)
    size = n // parts
    return [items[i * size:(i + 1) * size] for i in range(parts)]


def constant(seed, n=2000):
    rng = random.Random(seed)
    base = 1e8
    return [(rng.randrange(1, 10), base) for _ in range(n)]


def with_bad(seed, n=1000):
    rng = random.Random(seed)
    items = [(rng.randrange(1, 10), rng.uniform(-1e3, 1e3)) for _ in range(n)]
    items[3] = (0, 5.0)
    items[5] = (2, float("nan"))
    items[8] = (3, float("inf"))
    items[11] = (4, float("-inf"))
    return items


def blocks(data, size):
    return [data[i:i + size] for i in range(0, len(data), size)]


def sizes_for(length, step):
    step = max(1, int(step))
    out = []
    left = length
    while left > 0:
        out.append(min(step, left))
        left -= step
    return out

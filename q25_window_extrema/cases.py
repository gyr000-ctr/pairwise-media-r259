# -*- coding: utf-8 -*-
"""种子语料：被任意字节边界切开的小端 int32 数值流。"""
import array
import random
import sys


def encode(values):
    arr = array.array("i", [int(v) for v in values])
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def random_walk(seed, n=8000, span=1000):
    rng = random.Random(seed)
    out = []
    v = 0
    for _ in range(n):
        v += rng.randrange(-span, span + 1)
        out.append(v)
    return out


def zigzag(seed, n=8000, block=64):
    rng = random.Random(seed)
    out = []
    for i in range(n // block):
        step = 1 if i % 2 == 0 else -1
        start = rng.randrange(-(1 << 20), 1 << 20)
        out.extend(start + step * k for k in range(block))
    return out


def plateaus(seed, n=8000, run=37):
    rng = random.Random(seed)
    out = []
    while len(out) < n:
        v = rng.randrange(-(1 << 16), 1 << 16)
        out.extend([v] * run)
    return out[:n]


def lcg_stream(seed, n=1 << 20):
    x = seed & 0xFFFFFFFF
    out = array.array("i")
    for _ in range(n):
        x = (1103515245 * x + 12345) & 0xFFFFFFFF
        out.append(x - 0x80000000)
    return out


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

# -*- coding: utf-8 -*-
"""种子语料：带记录头与变长长度字段的 TLV 流。"""
import random

MAGIC = 0xA5


def leb128(value):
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


def record(tag, payload):
    return bytes((MAGIC, tag & 0xFF)) + leb128(len(payload)) + bytes(payload)


def overlong_length(tag, payload=b""):
    """长度字段用了 6 组，超过上限。"""
    return bytes((MAGIC, tag & 0xFF)) + b"\x80" * 6 + b"\x01" + bytes(payload)


def oversize_length(tag):
    """长度超过默认上限，后面跟着与长度无关的填充字节。"""
    return bytes((MAGIC, tag & 0xFF)) + leb128(1 << 20) + b"\x00" * 4


def make_stream(seed, n_frames=60, corrupt_every=13, garbage=0):
    rng = random.Random(seed)
    out = bytearray()
    for i in range(n_frames):
        ln = rng.randrange(0, 600)
        payload = bytes(rng.randrange(256) for _ in range(ln))
        if corrupt_every and i and i % corrupt_every == 0:
            if i % 2:
                out += overlong_length(rng.randrange(256), payload[:8])
            else:
                out += oversize_length(rng.randrange(256))
        else:
            out += record(rng.randrange(256), payload)
    if garbage:
        out += bytes(rng.randrange(0, MAGIC) for _ in range(garbage))
    return bytes(out)


def big_stream(seed, total):
    rng = random.Random(seed)
    out = bytearray()
    while len(out) < total:
        ln = rng.randrange(180, 1800)
        out += record(rng.randrange(256), bytes(rng.randrange(256) for _ in range(ln)))
    return bytes(out)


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

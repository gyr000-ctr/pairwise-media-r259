# -*- coding: utf-8 -*-
"""分片加权归约组件。

上游把同一份样本流按任意字节数切块推送。每个样本固定 12 字节、小端：

    weight  uint32（取值 1..2^32-1）
    value   float64

块边界可能落在样本中间。snapshot() 返回三元组 (weight_sum, mean, m2)：

    weight_sum  已接纳样本的权重之和
    mean        加权均值 Σ(w·x) / Σw
    m2          加权二阶中心矩 Σ w·(x-mean)²

weight 为 0、value 非有限（NaN、正负无穷）的样本不计入统计，计入 rejected。
merge(other) 把两个独立累计的状态并成一个，结果应与把这些样本按同一顺序喂给单个状态一致。
finish() 时不足一个样本的残片计入 rejected。

实现要点
--------
不保存原始样本，常数内存。每个状态保存：

    S  = Σ w                  （int，权重精确可加，永不溢出）
    T  = Σ w·(x-A)            （A = 状态内首个被接纳样本的值，固定锚点）
    V  = Σ w·(x-A)²

T、V 用 double-double（Dekker 乘积 + TwoSum 补偿 + 一次 fsum 归一化，约 106 位
有效位）逐样本累加，每个样本只引入约 eps² 的相对误差，不随样本数漂移；全局量
由锚点坐标换算：

    mean = A + T / S
    m2   = V - T²/S          （Cauchy-Schwarz 保证 0 ≤ T²/S ≤ V）

直接用 Q = Σw·x² 会因量级差（如 x≈1e8、方差≈1e2）发生灾难性抵消；相对锚点
的二阶和只在数据自身的尺度内抵消，再配合 double-double 的低位，权重量级悬殊
（1 与 2^32-1 混合）也不吞位，按 1 字节逐条切块同样不随样本数漂移。

合并时 S、T、V 都可逐项相加；锚点不同就用恒等式把 other 的 (T, V) 换到 self
的锚点上：

    T' = T + k·S            （k = A_other - A_self）
    V' = V + 2·k·T + k²·S

换锚点这一步做了额外防护：k 用 TwoSum 精确拆成 hi+lo（k 的舍入误差会乘上
上万样本的 S），每样本的 x-A 也用 TwoSum 拆成精确差（固定锚点的减法偏差会
被逐条切块放大），各项的 hi/lo 再用 fsum 一次求和。因此换锚点后 V' 与合并
后的真实二阶矩同量级，不产生新的抵消；乱序合并、重复并入和逐条喂入得到同一
结果（double-double 末位以内）。

snapshot 里当锚点离数据簇很远、V 与 m2 量级悬殊时，会把锚点平移到当前均值
处（恒等变换）再算一次 m2；两次都用 double-double，把抵消限制在数据自身
尺度内。

畸形输入全部本地化处理，不抛异常、不越界，处理完仍可继续：
    - 非 bytes/bytearray/memoryview 的块：rejected += 1；
    - weight == 0 或 NaN / |value| > 1e308：rejected += 1，样本跳过；
    - 不足 12 字节的残片留在 _tail 与下块续接，finish() 时计 1 次 rejected；
    - merge 时丢弃自身残片（与参照一致，不计 rejected）；
    - 极端量级导致累加器溢出时，m2 饱和到 +inf、mean 饱和到 ±inf，绝不返回 NaN。

线程安全：push / snapshot / merge / finish 各自加锁；merge 按 id 顺序取两把锁，
不会死锁，也不产生数据竞争。
"""

import math
import struct
import threading

_PACK = struct.Struct("<Id")
_UNPACK = _PACK.unpack_from
_SAMPLE = _PACK.size  # 12
_LIMIT = 1e308

# double-double 拆分常数（Dekker）：2^27 + 1
_SPLIT = 134217729.0
# Splenger 定理：超过该量级时 _SPLIT 相乘会溢出
_SAFE = 1e289


def _two_prod(a, b):
    """Dekker 乘法：返回 a*b 的 (hi, lo)，hi+lo == a*b（实数意义）。"""
    p = a * b
    if not (-_SAFE < a < _SAFE) or not (-_SAFE < b < _SAFE):
        return p, 0.0  # 极端量级下放弃补偿项，避免拆分常数溢出
    ca = _SPLIT * a
    ahi = ca - (ca - a)
    alo = a - ahi
    cb = _SPLIT * b
    bhi = cb - (cb - b)
    blo = b - bhi
    err = ((ahi * bhi - p) + ahi * blo + alo * bhi) + alo * blo
    return p, err


def _two_sum(a, b):
    """TwoSum：返回 (s, e)，s = fl(a+b)，e 满足 s+e == a+b（实数意义）。"""
    s = a + b
    bb = s - a
    err = (a - (s - bb)) + (b - bb)
    return s, err


def _dd_add(hi, lo, x):
    """把 double x 加入 double-double 累加器，返回新的 (hi, lo)。"""
    s = hi + x
    bb = s - hi
    err = (hi - (s - bb)) + (x - bb)
    lo += err
    hi2 = s + lo
    lo2 = lo - (hi2 - s)
    return hi2, lo2


def _dd_sum(values):
    """把若干 double 精确求和，返回 double-double (hi, lo)。

    用 math.fsum 两次：第一次得到正确舍入的总和 hi，第二次对 (values + [-hi])
    求和得到残差 lo（正确舍入为 double）。hi + lo 即原和的 2 倍精度表示。
    极端量级（|和| 或中间部分和溢出 double）时退回普通求和，只保证不崩、
    不返回 NaN：溢出即饱和为 ±inf。
    """
    try:
        hi = math.fsum(values)
        lo = math.fsum(values + [-hi])
    except (OverflowError, ValueError):
        hi = sum(values)
        lo = 0.0
        if math.isnan(hi):  # inf - inf 型：按 +inf 饱和，避免污染状态
            hi = math.inf
    h = hi + lo
    return h, lo - (h - hi)


def _dd_div(hi, lo, d):
    """double-double 除以 double d，返回新的 (hi, lo)。"""
    q1 = hi / d
    p1, e1 = _two_prod(q1, d)
    rem = ((hi - p1) - e1) + lo
    q2 = rem / d
    h = q1 + q2
    l = q2 - (h - q1)
    return h, l


def _reanchor(th, tl, vh, vl, s, shift):
    """把锚点平移到 anchor+shift（恒等变换，精确到 double-double 精度）：

        T' = T - shift·S
        V' = V - 2·shift·T + shift²·S
    """
    fs = float(s)
    ks_hi, ks_lo = _two_prod(shift, fs)              # shift·S
    cross_hi, cross_lo = _two_prod(2.0 * shift, th)  # 2·shift·T
    kk_hi, kk_lo = _two_prod(shift, ks_hi)           # shift²·S
    kk_lo += shift * ks_lo
    # 换锚点后 V 与 2·shift·T 常常相互抵消到只剩几个数量级；各项都带 hi/lo，
    # 用 fsum 一次精确求和，免得各自的舍入误差盖过最终的小差值。
    t_hi, t_lo = _dd_sum([th, tl, -ks_hi, -ks_lo])
    vh2, vl2 = _dd_sum([vh, vl, -cross_hi, -cross_lo,
                        -2.0 * shift * tl, kk_hi, kk_lo])
    return t_hi, t_lo, vh2, vl2


def _anchor_mean(th, tl, anchor, s):
    """mean = anchor + T/S，double-double 精度。"""
    qh, ql = _dd_div(th, tl, float(s))
    mh, ml = _dd_add(qh, ql, anchor)
    return mh + ml


def _centered_m2(th, tl, vh, vl, s):
    """m2 = V - T²/S，double-double 精度。"""
    p, e = _two_prod(th, th)
    e += 2.0 * th * tl + tl * tl
    qh, ql = _dd_div(p, e, float(s))
    mh, ml = _dd_add(vh, vl, -qh)
    mh, ml = _dd_add(mh, ml, -ql)
    return mh + ml


class WeightedReducer:
    """跨块、可乱序与重复并入的加权累计器（常数内存，仅标准库）。"""

    __slots__ = (
        "_s", "_th", "_tl", "_vh", "_vl", "_anchor",
        "_tail", "_lock", "rejected",
    )

    def __init__(self):
        self._s = 0        # Σ w（int）
        self._th = 0.0     # Σ w·(x-A)
        self._tl = 0.0
        self._vh = 0.0     # Σ w·(x-A)²
        self._vl = 0.0
        self._anchor = None
        self._tail = b""
        self._lock = threading.Lock()
        self.rejected = 0

    # ------------------------------------------------------------------ 入口
    def push(self, block):
        """接纳一块任意长度的字节；残片续到下块，畸形样本只计 rejected。"""
        if not isinstance(block, (bytes, bytearray, memoryview)):
            with self._lock:
                self.rejected += 1
            return
        if isinstance(block, memoryview):
            if block.c_contiguous and block.itemsize == 1:
                block = block.cast("B")
            else:
                block = block.tobytes()
        with self._lock:
            self._push(block)

    def _push(self, block):
        n = len(block)
        off = 0
        tail = self._tail
        if tail:
            need = _SAMPLE - len(tail)
            if n < need:
                self._tail = tail + bytes(block)
                return
            head = tail + bytes(block[:need])
            self._tail = b""
            off = need
            self._accept(_UNPACK(head, 0))
        usable = n - off
        usable -= usable % _SAMPLE
        rej = 0
        if usable:
            th, tl = self._th, self._tl
            vh, vl = self._vh, self._vl
            s = self._s
            anchor = self._anchor
            limit = _LIMIT
            unpack = _UNPACK
            dd_add = _dd_add
            two_sum = _two_sum
            two_prod = _two_prod
            for pos in range(off, off + usable, _SAMPLE):
                w, x = unpack(block, pos)
                if w == 0 or x != x or x > limit or x < -limit:
                    rej += 1
                    continue
                if anchor is None:
                    anchor = x
                # d = x - anchor 用 TwoSum 拆成精确的 dh+dl：锚点固定时每样本的
                # 减法舍入是系统性偏差，逐条切碎后会被放大。
                dh, dl = two_sum(x, -anchor)
                dw_hi, dw_lo = two_prod(float(w), dh)
                dw_lo += w * dl
                dv_hi, dv_lo = two_prod(dw_hi, dh)
                dv_lo += dw_lo * dh
                dv_lo += dw_hi * dl
                dv_lo += dw_lo * dl
                th, tl = dd_add(th, tl, dw_hi)
                th, tl = dd_add(th, tl, dw_lo)
                vh, vl = dd_add(vh, vl, dv_hi)
                vh, vl = dd_add(vh, vl, dv_lo)
                s += w
            self._th, self._tl = th, tl
            self._vh, self._vl = vh, vl
            self._s = s
            self._anchor = anchor
        if rej:
            self.rejected += rej
        if off + usable < n:
            self._tail = bytes(block[off + usable:])

    def _accept(self, sample):
        """接纳一个已对齐的 (w, x)（供残片续接路径使用）。"""
        w, x = sample
        if w == 0 or x != x or x > _LIMIT or x < -_LIMIT:
            self.rejected += 1
            return
        if self._anchor is None:
            self._anchor = x
        dh, dl = _two_sum(x, -self._anchor)
        dw_hi, dw_lo = _two_prod(float(w), dh)
        dw_lo += w * dl
        dv_hi, dv_lo = _two_prod(dw_hi, dh)
        dv_lo += dw_lo * dh
        dv_lo += dw_hi * dl
        dv_lo += dw_lo * dl
        self._th, self._tl = _dd_add(self._th, self._tl, dw_hi)
        self._th, self._tl = _dd_add(self._th, self._tl, dw_lo)
        self._vh, self._vl = _dd_add(self._vh, self._vl, dv_hi)
        self._vh, self._vl = _dd_add(self._vh, self._vl, dv_lo)
        self._s += w

    # ------------------------------------------------------------------ 查询
    def snapshot(self):
        """返回 (weight_sum, mean, m2)；空状态为 (0, 0.0, 0.0)。"""
        with self._lock:
            return self._snapshot()

    def _snapshot(self):
        s = self._s
        if not s:
            return (0, 0.0, 0.0)
        finite = math.isfinite
        th, tl = self._th, self._tl
        vh, vl = self._vh, self._vl
        anchor = self._anchor
        if finite(th) and finite(tl) and finite(vh) and finite(vl):
            # 均值始终在原始锚点坐标下用 double-double 换算，不经过任何
            # 中间舍入，故与锚点离数据多远无关。
            mean = _anchor_mean(th, tl, anchor, s)
            m2 = _centered_m2(th, tl, vh, vl, s)
            v = vh + vl
            # 锚点离数据簇很远时 V 与 m2 量级悬殊、抵消严重；把锚点平移到
            # 当前均值处（恒等变换）重算，抵消只剩数据自身尺度内的部分。
            if v > 0.0 and (not finite(m2) or m2 < 1e-2 * v):
                th2, tl2, vh2, vl2 = _reanchor(
                    th, tl, vh, vl, s, mean - anchor)
                m2 = _centered_m2(th2, tl2, vh2, vl2, s)
            if finite(mean) and finite(m2):
                if m2 < 0.0:
                    m2 = 0.0
                return (s, mean, m2)
        # 极端量级下 double-double 溢出：m2 数学上非负，饱和到 +inf，
        # mean 按锚点公式给出（同样可能饱和），绝不返回 NaN。
        t = th + tl
        if t != t:  # NaN
            mean = math.inf
        else:
            mean = anchor + t / s
            if mean != mean:
                mean = math.inf
        return (s, mean, math.inf)

    # ------------------------------------------------------------------ 合并
    def merge(self, other):
        """把 other 的累计并入 self；两者皆可继续使用。"""
        if other is self:
            return self
        if id(self) < id(other):
            first, second = self._lock, other._lock
        else:
            first, second = other._lock, self._lock
        with first:
            with second:
                self._merge_locked(other)
        return self

    def _merge_locked(self, other):
        s2 = other._s
        self.rejected += other.rejected
        self._tail = b""
        if not s2:
            return
        th, tl = other._th, other._tl
        vh, vl = other._vh, other._vl
        if not self._s:
            self._s = s2
            self._th, self._tl = th, tl
            self._vh, self._vl = vh, vl
            self._anchor = other._anchor
            return
        # 两个锚点之差也要精确：k 的舍入误差会乘上 S（可达上万个样本），
        # 直接把 T 的低位带偏。用 TwoSum 拿到 (kh, kl) 使 kh+kl == A2-A1。
        kh, kl = _two_sum(other._anchor, -self._anchor)
        if kh != 0.0 or kl != 0.0:
            # 把 other 的 (T, V) 从锚点 A_other 换到 A_self：
            #   T' = T + k·S
            #   V' = V + 2·k·T + k²·S
            #
            # 各项都保留 hi/lo，最后用 fsum 一次性精确求和。
            fs2 = float(s2)
            ks_hi, ks_lo = _two_prod(kh, fs2)
            ks_lo += kl * fs2
            cross_hi, cross_lo = _two_prod(2.0 * kh, th)
            cross_lo += 2.0 * kh * tl + 2.0 * kl * th
            kk_hi, kk_lo = _two_prod(kh, ks_hi)
            kk_lo += kh * ks_lo + kl * ks_hi
            t_hi, t_lo = _dd_sum([th, tl, ks_hi, ks_lo])
            vh2, vl2 = _dd_sum([vh, vl, cross_hi, cross_lo, kk_hi, kk_lo])
            th, tl = t_hi, t_lo
            vh, vl = vh2, vl2
        self._s += s2
        self._th, self._tl = _dd_sum([self._th, self._tl, th, tl])
        self._vh, self._vl = _dd_sum([self._vh, self._vl, vh, vl])

    # ------------------------------------------------------------------ 结束
    def finish(self):
        """结束输入：残片计 rejected 后丢掉，返回最终快照（可继续 push）。"""
        with self._lock:
            if self._tail:
                self._tail = b""
                self.rejected += 1
            return self._snapshot()

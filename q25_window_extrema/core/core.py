# -*- coding: utf-8 -*-
"""窗口极值统计组件。

上游把同一份小端 int32 数值流按任意字节数切块推送，块边界可能落在一个数值中间。
组件维护长度为 window 的滑动窗口，snapshot() 返回三元组 (count, minimum, maximum)：

    count    当前窗口内的数值个数（窗口未满时等于已接纳个数）
    minimum  窗口内最小值
    maximum  窗口内最大值

窗口为空时 minimum 与 maximum 均为 0。window 小于 1 时构造失败。
非字节类型的块计入 rejected；finish() 时不足一个数值的残片也计入 rejected。

实现要点：

* 维护一对单调队列：min 队列按数值非递减、max 队列按数值非递增，只保留「仍可能
  成为窗口极值」的候选。新值入队时从队尾弹掉确定无用的候选；队首序号早于窗口
  左沿时前移淘汰。snapshot 直接读两队队首，O(1)，与 window 无关，所以无论窗口
  多大、无论多频繁地观察，单次取极值都是常数开销。
* 序号与数值分别放在 array('q') / array('i') 中，逐项约 12 字节，且不构造 Python
  对象。随机、平坦、缓慢变化的指标流候选极少，窗口内常驻只有个位数项；最坏情形
  是窗口内持续长程单调，此时队列至多 window 项（严格单调时一个队列满、另一个只
  留队首，合计约 window 项），额外内存由数据峰值形态决定，与输入总长无关。
* 队首只前移下标、不搬家；积压过多时整体压实一次，摊还 O(1)，array 不会只涨不缩。
* 常驻只有「跨块残片」和这两条队列，绝不累计全部历史，长跑常驻不随输入增长。
* push 用 struct.iter_unpack 解码；块落在数值中间时，余下不足 4 字节的残片留到
  下一块拼接，因此任意切点都还原出同一序列。
* 所有畸形输入（非字节块、空块、窗口小于 1、尾部残缺）都被就地拒绝或吸收，
  之后实例仍可继续使用；对外语义与只读参照一致。
"""

from array import array
from struct import Struct

_UNPACK = Struct("<i").iter_unpack
_COMPACT_MIN = 64  # 队首下标至少积压这么多、且超过有效长度一半时才整体压实


class SlidingExtrema:
    __slots__ = ("window", "rejected", "_tail", "_nxt",
                 "_s1", "_v1", "_h1", "_s2", "_v2", "_h2")

    def __init__(self, window):
        w = int(window)
        if w < 1:
            raise ValueError("window 至少为 1")
        self.window = w
        self.rejected = 0
        self._tail = b""        # 不足一个 int32 的跨块残片
        self._nxt = 0           # 已接纳的数值总数（可超过 window）
        self._s1 = array("q")   # min 队列的入流序号，递增
        self._v1 = array("i")   # 对应数值，非递减
        self._h1 = 0            # min 队列有效区间起点
        self._s2 = array("q")   # max 队列的入流序号，递增
        self._v2 = array("i")   # 对应数值，非递增
        self._h2 = 0            # max 队列有效区间起点

    # ------------------------------------------------------------------ push

    def push(self, block):
        """接纳一块任意长度的字节。"""
        if not isinstance(block, (bytes, bytearray, memoryview)):
            self.rejected += 1
            return
        if not block:  # 空块：既不拒绝也不改变状态
            return
        if isinstance(block, memoryview):
            # 规整非连续视图、多维或非字节格式的视图
            block = block.tobytes()

        tail = self._tail
        if tail:
            # 有残片时必须拼接；只在这一支多复制一块
            data = tail + block
            self._tail = b""
        else:
            data = block

        usable = len(data) & ~3
        if usable == 0:
            self._tail = bytes(data)
            return
        if usable != len(data):
            self._tail = bytes(data[usable:])
            data = data[:usable]
        if not isinstance(data, bytes):
            data = bytes(data)

        self._push(data)

    def _push(self, data):
        s1 = self._s1
        v1 = self._v1
        h1 = self._h1
        s2 = self._s2
        v2 = self._v2
        h2 = self._h2
        nxt = self._nxt
        w = self.window
        l1 = len(s1)
        l2 = len(s2)
        for (v,) in _UNPACK(data):
            cut = nxt - w
            i = nxt
            nxt += 1
            # min 队列：先弹滑出窗口的队首，再弹尾上不再可能成为最小值的候选
            while h1 < l1 and s1[h1] <= cut:
                h1 += 1
            while l1 > h1 and v1[l1 - 1] >= v:
                v1.pop()
                s1.pop()
                l1 -= 1
            s1.append(i)
            v1.append(v)
            l1 += 1
            # max 队列同理
            while h2 < l2 and s2[h2] <= cut:
                h2 += 1
            while l2 > h2 and v2[l2 - 1] <= v:
                v2.pop()
                s2.pop()
                l2 -= 1
            s2.append(i)
            v2.append(v)
            l2 += 1
        self._nxt = nxt
        self._h1 = h1
        self._h2 = h2
        # 队首下标积压过多时整体压实，避免 array 只涨不缩
        if h1 > _COMPACT_MIN and h1 + h1 > l1:
            del s1[:h1]
            del v1[:h1]
            self._h1 = 0
        if h2 > _COMPACT_MIN and h2 + h2 > l2:
            del s2[:h2]
            del v2[:h2]
            self._h2 = 0

    # -------------------------------------------------------------- snapshot

    def snapshot(self):
        """返回 (count, minimum, maximum)。"""
        n = self._nxt
        if not n:
            return (0, 0, 0)
        w = self.window
        return (n if n < w else w, self._v1[self._h1], self._v2[self._h2])

    def finish(self):
        """结束输入，返回最终的 (count, minimum, maximum)。"""
        if self._tail:
            self.rejected += 1
            self._tail = b""
        return self.snapshot()

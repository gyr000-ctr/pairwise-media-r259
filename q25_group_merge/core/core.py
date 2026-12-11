# -*- coding: utf-8 -*-
"""变长组批量合并组件（流式增量实现）。

上游把带组号的记录按批推送。一批之内记录依次紧挨排列，记录之间没有分隔符：

    组号(变长整数) | 数值(变长整数)

组号与数值都按 64 位有符号整数编码：先做之字形映射成无符号整数，再按 7 位一组、
低位组在前编码，每组最高位为 1 表示后面还有一组，最多 10 组。
一条记录可能被切在两批之间。

merge() 返回逐组汇总，元素为 (group, count, total, minimum, maximum)，按 group 升序：

    count      该组记录条数
    total      该组数值之和
    minimum    该组数值最小值
    maximum    该组数值最大值

编码非法（组数超过上限、数值超出 64 位范围）或流末尾残缺的记录计入 rejected，
并从该记录已读入的字节之后继续解析，不影响其余记录。

实现要点：

* 增量解析，不缓存整批：每批到达就向前解析，只有“当前记录还没读完”时才把它
  已见到的原始字节（≤ 20 字节）留在缓冲里，下一批到达时接上续读。批切得再碎也
  不丢记录；常驻内存与批大小无关，只与组数有关。
* 一条记录最多 20 字节即可得出判定（每个变长整数至多 10 字节），因此续接时最多
  再取 20 字节就能补完半条记录，不存在无界增长。
* 判定规则与参照一致：
    - 第 10 组（已累积 63 位）只允许取 0 或 1，否则判“数值超出 64 位范围”；
    - 需要第 11 组（累计移位超过 63）判“组数超限”；
    - 判坏后丢弃该整数已读字节，从下一字节继续找记录起点。
* 逐组汇总用 dict 累积；merge() 每次按组号升序生成新列表，可重复调用。
* 非 bytes/bytearray/memoryview 的批次按参照语义计入 rejected。
* rejected 的更新时机与参照一致：正常批次不改它，merge()/finish() 时按
  “批次拒绝 + 解析拒绝 + （已 finish 且仍有残缺尾巴 ? 1 : 0）”重算。
* 所有公开方法持实例锁，同一实例被多线程并发调用时状态不被撕裂；不同实例之间
  没有共享可变状态，八线程各持一个实例的结果与单线程一致。
"""

import threading

_CAP = 20  # 一条记录的编码上限：两个变长整数各最多 10 字节


class GroupMerger:
    def __init__(self):
        # 跨批未读完的那条记录的原始字节（从它的组号首字节起）。
        self._buf = bytearray(_CAP)
        self._buf_used = 0
        self._rows = {}            # group -> [count, total, min, max]
        self._parse_rejected = 0   # 解析层面拒绝的记录数
        self._bad_blocks = 0       # 不能当作字节的批次
        self._final = False
        self.rejected = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ 输入
    def add_batch(self, data):
        """加入一批字节。"""
        with self._lock:
            if not isinstance(data, (bytes, bytearray, memoryview)):
                # 与参照逐字一致：只有不可接受的批次会在 add_batch 里动 rejected。
                self._bad_blocks += 1
                self.rejected = self._bad_blocks
                return
            if isinstance(data, memoryview) and not (
                    data.format == "B" and data.itemsize == 1
                    and data.c_contiguous and data.ndim == 1):
                # 与参照一致：非字节/非连续/多维视图按完整字节序列处理。
                data = bytes(data)
            n = len(data)
            pos = 0
            while pos < n:
                if self._buf_used:
                    # 冷路径：接上上一批留下的半条记录。一条记录最多 _CAP 字节
                    # 就会得出判定，取 ≤ _CAP 字节即可补完，不必缓存整批。
                    used = self._buf_used
                    take = n - pos
                    if take > _CAP:
                        take = _CAP
                    prefix = bytes(self._buf[:used]) + bytes(data[pos:pos + take])
                    self._buf_used = 0
                    self._scan(prefix, 0, len(prefix))
                    pos += take
                else:
                    self._scan(data, pos, n)
                    pos = n

    # ------------------------------------------------------------- 主扫描
    def _scan(self, data, pos, n):
        """从 pos 起逐条解析 data[0:n]；末尾不完整的记录存入缓冲。"""
        rows = self._rows
        buf = self._buf
        while pos < n:
            start = pos
            # ---- 组号 ----
            u = 0
            shift = 0
            while True:
                if pos >= n:
                    c = pos - start
                    buf[:c] = data[start:pos]
                    self._buf_used = c
                    return
                b = data[pos]
                pos += 1
                if shift == 63:
                    if (b & 0x7F) > 1:
                        self._parse_rejected += 1
                        break
                u |= (b & 0x7F) << shift
                if not b & 0x80:
                    g = (u >> 1) ^ -(u & 1)
                    # ---- 数值 ----
                    v = 0
                    shift = 0
                    while True:
                        if pos >= n:
                            c = pos - start
                            buf[:c] = data[start:pos]
                            self._buf_used = c
                            return
                        b = data[pos]
                        pos += 1
                        if shift == 63:
                            if (b & 0x7F) > 1:
                                self._parse_rejected += 1
                                break
                        v |= (b & 0x7F) << shift
                        if not b & 0x80:
                            x = (v >> 1) ^ -(v & 1)
                            row = rows.get(g)
                            if row is None:
                                rows[g] = [1, x, x, x]
                            else:
                                row[0] += 1
                                row[1] += x
                                if x < row[2]:
                                    row[2] = x
                                elif x > row[3]:
                                    row[3] = x
                            break
                        shift += 7
                        if shift > 63:
                            self._parse_rejected += 1
                            break
                    break
                shift += 7
                if shift > 63:
                    self._parse_rejected += 1
                    break

    def _sync_rejected(self):
        """按参照的时机合并拒绝计数：解析拒绝恒在，流尾残缺仅在 finish 之后计入。"""
        self.rejected = (self._bad_blocks + self._parse_rejected
                         + (1 if self._final and self._buf_used else 0))

    # ---------------------------------------------------------------- 输出
    def merge(self):
        """返回逐组汇总列表。"""
        with self._lock:
            self._sync_rejected()
            rows = self._rows
            return [(g, rows[g][0], rows[g][1], rows[g][2], rows[g][3])
                    for g in sorted(rows)]

    def finish(self):
        """结束输入，返回逐组汇总列表。

        与参照一致：结束后若仍有未读完的记录，计一次 rejected 并留在缓冲里；
        之后若再 add_batch 补齐，它仍能被正常解析（拒绝计数随之回落）。
        """
        with self._lock:
            self._final = True
            self._sync_rejected()
            rows = self._rows
            return [(g, rows[g][0], rows[g][1], rows[g][2], rows[g][3])
                    for g in sorted(rows)]

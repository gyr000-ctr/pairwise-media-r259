# -*- coding: utf-8 -*-
"""TLV 编码流组件。

线上记录按下面的顺序紧挨排列，字段之间没有空隙：

    0xA5 | tag(1 字节) | 长度(变长整数) | payload(长度字节)

长度是 7 位一组的变长无符号整数，低位组在前，每组最高位为 1 表示后面还有一组，
最多 5 组；payload 长度不得超过构造参数 max_payload（默认 4096）。

调用方把同一段流按任意字节数切成若干块依次传入 feed()，结束后调用 finish()。
feed() 返回本次新判出的记录，元素为 (tag, payload)；finish() 返回剩余记录。
畸形记录（长度组数超限、长度超过 max_payload、流末尾残缺）计入 rejected，
并从该记录首字节之后继续向后寻找记录起点，不影响其后的记录；
不属于任何记录起点的散字节直接跳过，不计数。

实现要点：块间只保留未判完的残尾（正常最多一条记录的长度），不重扫已消费字节；
跳过非记录起点用 C 层的 bytes.find，避免逐字节 Python 循环；所有状态都在实例上，
同一实例不被并发共享，多个实例之间没有任何共享可变状态。
"""

_MAGIC = 0xA5
_MAGIC_B = b"\xa5"


class TlvStream:
    def __init__(self, max_payload=4096):
        self._max = int(max_payload)
        self._buf = b""
        self._done = False
        self.accepted = 0
        self.rejected = 0

    def feed(self, chunk):
        """接纳一块字节，返回本次新判出的记录列表。"""
        if self._done:
            raise ValueError("feed() 在 finish() 之后不可调用")
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            self.rejected += 1
            return []

        buf = self._buf
        data = buf + bytes(chunk) if buf else bytes(chunk)
        n = len(data)
        out = []
        append = out.append
        find = data.find
        magic = _MAGIC
        magic_b = _MAGIC_B
        max_payload = self._max
        pos = 0
        rejected = 0
        accepted = 0

        while pos < n:
            if data[pos] != magic:
                pos = find(magic_b, pos)
                if pos < 0:
                    pos = n
                    break
            # 记录起点：此处必有 0xA5
            if pos + 2 > n:
                break  # 只有魔数，tag 还没到

            j = pos + 2
            val = 0
            shift = 0
            state = 0  # 0=继续 1=残尾 2=完整 3=组数超限
            while True:
                if j >= n:
                    state = 1
                    break
                b = data[j]
                j += 1
                val |= (b & 0x7F) << shift
                if not b & 0x80:
                    state = 2
                    break
                shift += 7
                if shift > 28:
                    state = 3
                    break

            if state == 1:
                break  # 长度字段没读完，整条留到下一块
            if state == 3:
                rejected += 1
                pos += 1  # 从该记录首字节之后重新找起点
                continue
            if val > max_payload:
                rejected += 1
                pos += 1
                continue

            end = j + val
            if end > n:
                break  # 正文没到齐，整条留到下一块

            append((data[pos + 1], data[j:end]))
            accepted += 1
            pos = end

        self._buf = data[pos:]
        if rejected:
            self.rejected += rejected
        if accepted:
            self.accepted += accepted
        return out

    def finish(self):
        """结束输入，返回剩余记录列表。"""
        self._done = True
        if self._buf:
            self.rejected += 1
            self._buf = b""
        return []

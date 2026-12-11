# -*- coding: utf-8 -*-
"""TLV 编码流组件（桩）。

线上记录按下面的顺序紧挨排列，字段之间没有空隙：

    0xA5 | tag(1 字节) | 长度(变长整数) | payload(长度字节)

长度是 7 位一组的变长无符号整数，低位组在前，每组最高位为 1 表示后面还有一组，
最多 5 组；payload 长度不得超过构造参数 max_payload（默认 4096）。

调用方把同一段流按任意字节数切成若干块依次传入 feed()，结束后调用 finish()。
feed() 返回本次新判出的记录，元素为 (tag, payload)；finish() 返回剩余记录。
畸形记录（长度组数超限、长度超过 max_payload、流末尾残缺）计入 rejected，
并从该记录首字节之后继续向后寻找记录起点，不影响其后的记录；
不属于任何记录起点的散字节直接跳过，不计数。
"""


class TlvStream:
    def __init__(self, max_payload=4096):
        raise NotImplementedError

    def feed(self, chunk):
        """接纳一块字节，返回本次新判出的记录列表。"""
        raise NotImplementedError

    def finish(self):
        """结束输入，返回剩余记录列表。"""
        raise NotImplementedError

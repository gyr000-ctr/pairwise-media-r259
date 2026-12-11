# -*- coding: utf-8 -*-
"""变长组批量合并组件（桩）。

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
"""


class GroupMerger:
    def __init__(self):
        raise NotImplementedError

    def add_batch(self, data):
        """加入一批字节。"""
        raise NotImplementedError

    def merge(self):
        """返回逐组汇总列表。"""
        raise NotImplementedError

    def finish(self):
        """结束输入，返回逐组汇总列表。"""
        raise NotImplementedError

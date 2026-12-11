# -*- coding: utf-8 -*-
"""窗口极值统计组件（桩）。

上游把同一份小端 int32 数值流按任意字节数切块推送，块边界可能落在一个数值中间。
组件维护长度为 window 的滑动窗口，snapshot() 返回三元组 (count, minimum, maximum)：

    count    当前窗口内的数值个数（窗口未满时等于已接纳个数）
    minimum  窗口内最小值
    maximum  窗口内最大值

窗口为空时 minimum 与 maximum 均为 0。window 小于 1 时构造失败。
非字节类型的块计入 rejected；finish() 时不足一个数值的残片也计入 rejected。
"""


class SlidingExtrema:
    def __init__(self, window):
        raise NotImplementedError

    def push(self, block):
        """接纳一块任意长度的字节。"""
        raise NotImplementedError

    def snapshot(self):
        """返回 (count, minimum, maximum)。"""
        raise NotImplementedError

    def finish(self):
        """结束输入，返回最终的 (count, minimum, maximum)。"""
        raise NotImplementedError

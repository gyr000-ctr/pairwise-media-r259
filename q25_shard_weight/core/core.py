# -*- coding: utf-8 -*-
"""分片加权归约组件（桩）。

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
"""


class WeightedReducer:
    def __init__(self):
        raise NotImplementedError

    def push(self, block):
        """接纳一块任意长度的字节。"""
        raise NotImplementedError

    def snapshot(self):
        """返回 (weight_sum, mean, m2)。"""
        raise NotImplementedError

    def merge(self, other):
        raise NotImplementedError

    def finish(self):
        """结束输入，返回最终的 (weight_sum, mean, m2)。"""
        raise NotImplementedError

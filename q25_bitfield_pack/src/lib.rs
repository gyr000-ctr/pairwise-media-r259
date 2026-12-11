//! 位字段打包解包组件（桩）。
//!
//! 位流 MSB 优先：先压入的字段占用靠前的位，第一个字段从首字节最高位开始。
//! 位宽取 1..=64；字段值必须放得进位宽，放不进或位宽越界时该字段被拒绝，
//! 且不改动已写入的位流。finish() 之后末尾不足一字节的部分在低位补 0 并封口；
//! 封口后再压入字段同样被拒绝。
//!
//! BitPacker::bit_len() 返回字段位宽之和（不含补齐位），bytes() 返回封口后的全部字节。
//! BitUnpacker::new() 的位长若大于缓冲区容量按缓冲区容量计；pull() 在剩余位不足或
//! 位宽越界时返回 None，且不移动读取位置。

#[derive(Clone, Debug)]
pub struct BitPacker {
    _priv: (),
}

impl Default for BitPacker {
    fn default() -> Self {
        Self::new()
    }
}

impl BitPacker {
    pub fn new() -> Self {
        todo!("构造打包器")
    }

    pub fn with_capacity(capacity_bytes: usize) -> Self {
        todo!("按字节容量构造打包器")
    }

    pub fn push(&mut self, value: u64, width: u32) -> bool {
        todo!("压入一个位字段；位宽越界、值超宽或已封口时返回 false")
    }

    pub fn finish(&mut self) {
        todo!("封口：末尾不足一字节的部分在低位补 0")
    }

    pub fn bytes(&self) -> &[u8] {
        todo!("返回封口后的全部字节")
    }

    pub fn bit_len(&self) -> usize {
        todo!("返回字段位宽之和，不含补齐位")
    }

    pub fn rejected(&self) -> u64 {
        todo!("返回被拒绝的字段数")
    }

    pub fn clear(&mut self) {
        todo!("清空位流、计数与封口状态")
    }
}

#[derive(Clone, Debug)]
pub struct BitUnpacker<'a> {
    _priv: core::marker::PhantomData<&'a [u8]>,
}

impl<'a> BitUnpacker<'a> {
    pub fn new(bytes: &'a [u8], bit_len: usize) -> Self {
        todo!("按位流与位数构造解包器")
    }

    pub fn pull(&mut self, width: u32) -> Option<u64> {
        todo!("取出一个位字段；剩余位不足或位宽越界时返回 None")
    }

    pub fn remaining_bits(&self) -> usize {
        todo!("返回尚未取出的位数")
    }
}

//! 位字段打包解包组件。
//!
//! 位流 MSB 优先：先压入的字段占用靠前的位，第一个字段从首字节最高位开始。
//! 位宽取 1..=64；字段值必须放得进位宽，放不进或位宽越界时该字段被拒绝，
//! 且不改动已写入的位流。finish() 之后末尾不足一字节的部分在低位补 0 并封口；
//! 封口后再压入字段同样被拒绝。
//!
//! BitPacker::bit_len() 返回字段位宽之和（不含补齐位），bytes() 返回封口后的全部字节。
//! BitUnpacker::new() 的位长若大于缓冲区容量按缓冲区容量计；pull() 在剩余位不足或
//! 位宽越界时返回 None，且不移动读取位置。
//!
//! 实现要点：
//! - 打包侧用寄存器累加器聚合字段，攒满 64 位就以整字大端冲刷，全程没有重叠的
//!   读-改-写字写，也没有逐位循环；混排位宽（1..=64）与定宽位流同一条快速路径。
//! - 56 字节以内的位流完全驻留栈上数组（零堆分配），溢出才升级为堆缓冲；
//!   已知规模时可用 with_capacity 预分配，之后 push 不再触发任何分配。
//! - 解包侧每次 pull 至多读两个 64 位字，尾部缺位补零安全读取，绝不越界。
//! - 全部畸形输入在入口处拦截，拒绝路径不改动任何状态，进程不会 panic 或越界。

/// 栈上内联缓冲的字节数；冲刷写字最多比逻辑长度多 7 字节，阈值取 64 - 8。
const INLINE_CAP: usize = 64;
/// 缓冲相对逻辑长度保留的尾部余量，保证任何时刻的整字写入都不越界。
const PAD: usize = 8;

#[derive(Clone, Debug)]
enum Store {
    /// 小位流直接驻留栈，避免任何堆分配。
    Inline {
        buf: [u8; INLINE_CAP],
        /// 已冲刷的整字字节数（finish 后等于位流总字节数）。
        len: usize,
    },
    /// 容量不够时升级为堆缓冲；容量始终比逻辑长度多 PAD 字节余量。
    Heap { buf: Vec<u8>, len: usize },
}

impl Store {
    #[inline]
    fn new() -> Self {
        Store::Inline {
            buf: [0u8; INLINE_CAP],
            len: 0,
        }
    }

    #[inline]
    fn with_capacity(cap: usize) -> Self {
        if cap <= INLINE_CAP - PAD {
            Store::new()
        } else {
            Store::Heap {
                buf: vec![0u8; cap + PAD],
                len: 0,
            }
        }
    }

    #[inline]
    fn len(&self) -> usize {
        match self {
            Store::Inline { len, .. } => *len,
            Store::Heap { len, .. } => *len,
        }
    }

    #[inline]
    fn bytes(&self) -> &[u8] {
        match self {
            Store::Inline { buf, len } => &buf[..*len],
            Store::Heap { buf, len } => &buf[..*len],
        }
    }

    /// 保证从偏移 0 起可完整写入 `need` 字节，并保留 PAD 字节的尾部余量。
    /// 仅在容量确实不够时才可能产生一次分配，容量足够时无分配。
    /// 内联不变量：任何整字冲刷都不越过 INLINE_CAP-PAD，故 need 超界即升级堆缓冲。
    #[inline]
    fn reserve(&mut self, need: usize) {
        match self {
            Store::Inline { .. } if need + PAD <= INLINE_CAP => {}
            Store::Inline { buf, len } => {
                let mut v = vec![0u8; (need * 2).max(need + PAD)];
                v[..*len].copy_from_slice(&buf[..*len]);
                *self = Store::Heap { buf: v, len: *len };
            }
            Store::Heap { buf, .. } if buf.len() >= need + PAD => {}
            Store::Heap { buf, len } => {
                // 翻倍与“当前需求 + 尾部余量”取较大者，避免容量看似够却越界。
                let cap = (buf.len() * 2).max(need + PAD);
                let mut v = vec![0u8; cap];
                v[..*len].copy_from_slice(&buf[..*len]);
                *buf = v;
            }
        }
    }

    #[inline]
    fn set_len(&mut self, new_len: usize) {
        match self {
            Store::Inline { len, .. } => *len = new_len,
            Store::Heap { len, .. } => *len = new_len,
        }
    }

    #[inline]
    fn as_mut_ptr(&mut self) -> *mut u8 {
        match self {
            Store::Inline { buf, .. } => buf.as_mut_ptr(),
            Store::Heap { buf, .. } => buf.as_mut_ptr(),
        }
    }

    #[inline]
    fn clear(&mut self) {
        match self {
            Store::Inline { buf, len } => {
                buf[..*len].fill(0);
                *len = 0;
            }
            Store::Heap { buf, len } => {
                buf[..*len].fill(0);
                *len = 0;
            }
        }
    }
}

#[derive(Clone, Debug)]
pub struct BitPacker {
    store: Store,
    /// 待冲刷的位累加器，有效位左对齐（从 bit63 起）。
    acc: u64,
    /// acc 中已累积的位数，范围 0..64。
    pending: u32,
    /// 已压入字段的位宽之和（不含封口补齐位）。
    bit_len: usize,
    /// 被拒绝的字段数。
    rejected: u64,
    /// 封口标记；封口后任何 push 都被拒绝。
    closed: bool,
}

impl Default for BitPacker {
    fn default() -> Self {
        Self::new()
    }
}

impl BitPacker {
    /// 构造打包器；56 字节以内的位流全程不触发堆分配。
    pub fn new() -> Self {
        BitPacker {
            store: Store::new(),
            acc: 0,
            pending: 0,
            bit_len: 0,
            rejected: 0,
            closed: false,
        }
    }

    /// 按字节容量预分配；容量内的所有压入都不会再触发堆分配。
    pub fn with_capacity(capacity_bytes: usize) -> Self {
        BitPacker {
            store: Store::with_capacity(capacity_bytes),
            acc: 0,
            pending: 0,
            bit_len: 0,
            rejected: 0,
            closed: false,
        }
    }

    /// 压入一个位字段。
    ///
    /// 位宽不在 1..=64、值超出位宽可表示范围或已经封口时返回 false，
    /// 且位流、位长与计数（除 rejected 外）保持不变，之后仍可继续压入合法字段。
    pub fn push(&mut self, value: u64, width: u32) -> bool {
        if self.closed || width == 0 || width > 64 {
            self.rejected += 1;
            return false;
        }
        // width == 64 时任何 u64 都放得下；其余位宽按掩码检查。
        let fits = width == 64 || value < (1u64 << width);
        if !fits {
            self.rejected += 1;
            return false;
        }

        // 本次冲刷（若发生）写在 flushed 偏移处，占 8 字节；finish 的尾部写出
        // 同样不超过最后一次 push 时的 flushed+8，预留 PAD 即保证整字写入不越界。
        self.store.reserve(self.flushed_bytes() + PAD);

        let w = width;
        if self.pending == 0 {
            // 空累加器：直接把字段左对齐装入，右侧空位留给后续字段/补齐。
            // w<=64，故 64-w 严格小于 64，移位不会溢出。
            self.acc = if w == 64 { value } else { value << (64 - w) };
            self.pending = w;
        } else {
            let free = 64 - self.pending; // pending>=1 ⇒ free<=63
            if w <= free {
                // 整字段可直接放进累加器；空位在右侧，自然补 0。
                self.acc |= value << (free - w);
                self.pending += w;
            } else {
                // 字段横跨一个冲刷边界：先填满当前累加器并冲刷，
                // 剩余位左对齐进入下一个累加器（右侧空位即后续补齐区）。
                // first=free 为当前累加器还能容纳的位数（free=0 时表示累加器已满，
                // 本字段一个位都进不去，直接冲刷）。rest=w-first 落在 1..=64：
                // rest=64 仅在累加器已满且字段恰为 64 位时出现，单独处理避免移位 64。
                let first = free;
                let rest = w - first;
                if first > 0 {
                    self.acc |= value >> rest;
                }
                self.flush_word();
                self.acc = if rest == 64 {
                    value
                } else {
                    (value & ((1u64 << rest) - 1)) << (64 - rest)
                };
                self.pending = rest;
            }
        }

        self.bit_len += w as usize;
        true
    }

    /// 封口：把累加器中不足 8 字节的尾部按大端写出，缺位在低位补 0。
    /// 重复封口幂等，不改变任何字节。
    pub fn finish(&mut self) {
        if self.closed {
            return;
        }
        if self.pending > 0 {
            let tail = self.pending.div_ceil(8); // 1..=8
            let word = self.acc.to_be_bytes();
            let off = self.flushed_bytes();
            // 位长取整保证 off + tail 不超过缓冲容量（reserve 已留 PAD 余量）。
            unsafe {
                core::ptr::copy_nonoverlapping(
                    word.as_ptr(),
                    self.store.as_mut_ptr().add(off),
                    tail as usize,
                );
            }
            self.store.set_len(off + tail as usize);
            self.acc = 0;
            self.pending = 0;
        }
        self.closed = true;
    }

    /// 返回封口后的全部字节（含末尾补齐位）；未封口时返回已冲刷的整字部分。
    pub fn bytes(&self) -> &[u8] {
        self.store.bytes()
    }

    /// 返回字段位宽之和，不含封口补齐位。
    pub fn bit_len(&self) -> usize {
        self.bit_len
    }

    /// 返回被拒绝的字段数。
    pub fn rejected(&self) -> u64 {
        self.rejected
    }

    /// 清空位流、计数与封口状态，回到可复用的初始状态。
    pub fn clear(&mut self) {
        self.store.clear();
        self.acc = 0;
        self.pending = 0;
        self.bit_len = 0;
        self.rejected = 0;
        self.closed = false;
    }

    /// 已冲刷到缓冲的整字字节数。
    /// 注意：内联缓冲升级为堆缓冲时不冲刷，故不能由 bit_len-pending 反推，
    /// 直接以缓冲的逻辑长度为准。
    #[inline]
    fn flushed_bytes(&self) -> usize {
        self.store.len()
    }

    /// 把累加器按大端整字写出，并推进逻辑长度。
    #[inline]
    fn flush_word(&mut self) {
        let off = self.flushed_bytes();
        unsafe {
            (self.store.as_mut_ptr().add(off) as *mut u64).write_unaligned(u64::to_be(self.acc));
        }
        self.store.set_len(off + 8);
        self.acc = 0;
        self.pending = 0;
    }
}

#[derive(Clone, Debug)]
pub struct BitUnpacker<'a> {
    bytes: &'a [u8],
    /// 位流声明位长（已按缓冲区容量截断）。
    bit_len: usize,
    /// 已取出的位数。
    pos: usize,
}

impl<'a> BitUnpacker<'a> {
    /// 按位流与位数构造解包器；bit_len 超过缓冲区容量时按容量截断。
    pub fn new(bytes: &'a [u8], bit_len: usize) -> Self {
        let cap = bytes.len() * 8;
        BitUnpacker {
            bytes,
            bit_len: bit_len.min(cap),
            pos: 0,
        }
    }

    /// 取出一个位字段。
    ///
    /// 位宽越界（不在 1..=64）或剩余位不足时返回 None，读取位置保持不动。
    pub fn pull(&mut self, width: u32) -> Option<u64> {
        if width == 0 || width > 64 {
            return None;
        }
        let w = width as usize;
        if self.pos + w > self.bit_len {
            return None;
        }

        let byte_off = self.pos / 8;
        let bit_off = (self.pos % 8) as u32;
        let value = if bit_off + w as u32 <= 64 {
            // 整块位于一个 64 位字内；尾部读由补零读取兜底，绝不越界。
            let word = self.load_padded(byte_off);
            (word << bit_off) >> (64 - w as u32)
        } else {
            // 跨两个字：取当前字剩余高位，再拼下一个字的高位部分。
            let first_bits = 64 - bit_off;
            let hi = self.load_padded(byte_off) << bit_off; // 当前字剩余位，左对齐
            let second_bits = w as u32 - first_bits;
            let lo = self.load_padded(byte_off + 8) >> (64 - second_bits);
            (hi >> (64 - first_bits) << second_bits) | lo
        };

        self.pos += w;
        Some(value)
    }

    /// 返回尚未取出的位数。
    pub fn remaining_bits(&self) -> usize {
        self.bit_len - self.pos
    }

    /// 大端读取从 byte_off 起的 8 字节；靠近缓冲尾部时缺位补 0，保证读取不越界。
    #[inline]
    fn load_padded(&self, byte_off: usize) -> u64 {
        let len = self.bytes.len();
        if byte_off + 8 <= len {
            let mut raw = [0u8; 8];
            raw.copy_from_slice(&self.bytes[byte_off..byte_off + 8]);
            u64::from_be_bytes(raw)
        } else if byte_off >= len {
            0
        } else {
            let mut raw = [0u8; 8];
            raw[..len - byte_off].copy_from_slice(&self.bytes[byte_off..len]);
            u64::from_be_bytes(raw)
        }
    }
}

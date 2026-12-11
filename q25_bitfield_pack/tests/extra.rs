//! 补充验证：
//! 1. 五类正确性场景：单字段、逐位宽递增、跨字节散位、封口补齐、空输入；
//! 2. 随机往返模糊（含堆缓冲升级路径）；
//! 3. 四类畸形输入模糊：零位宽、超 64 位宽、值超宽、封口后压入；
//! 4. 八线程并发打包与单线程逐条一致；
//! 5. 类型可跨线程移动（Send）。
//!
//! 全部只用标准库，不依赖任何第三方 crate。
use q25_bitfield_pack::{BitPacker, BitUnpacker};

fn bit_mask(width: u32) -> u64 {
    if width >= 64 {
        u64::MAX
    } else {
        (1u64 << width) - 1
    }
}

/// 朴素逐位参考实现，返回 (整数字节, 总位数)。
fn naive_pack(fields: &[(u64, u32)]) -> (Vec<u8>, usize) {
    let mut bits: Vec<u8> = Vec::new();
    for &(value, width) in fields {
        let mut k = width;
        while k > 0 {
            k -= 1;
            bits.push(((value >> k) & 1) as u8);
        }
    }
    let mut out = vec![0u8; bits.len().div_ceil(8)];
    for (i, &b) in bits.iter().enumerate() {
        if b == 1 {
            out[i / 8] |= 1u8 << (7 - (i % 8));
        }
    }
    (out, bits.len())
}

fn roundtrip(fields: &[(u64, u32)]) -> Vec<u8> {
    let (want_bytes, want_bits) = naive_pack(fields);
    let mut p = BitPacker::new();
    for &(v, w) in fields {
        assert!(p.push(v, w), "合法字段被拒绝：width={}", w);
    }
    p.finish();
    assert_eq!(p.bytes().to_vec(), want_bytes, "打包字节与朴素实现不一致");
    assert_eq!(p.bit_len(), want_bits, "bit_len 与字段位宽之和不一致");
    assert_eq!(p.rejected(), 0);

    let mut up = BitUnpacker::new(p.bytes(), p.bit_len());
    assert_eq!(up.remaining_bits(), want_bits);
    for &(v, w) in fields {
        assert_eq!(up.pull(w), Some(v), "解包值与原值不一致");
    }
    assert_eq!(up.remaining_bits(), 0);
    assert_eq!(up.pull(1), None);
    want_bytes
}

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self
            .0
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        self.0
    }
    fn width(&mut self) -> u32 {
        1 + (self.next() % 64) as u32
    }
}

// ---------- 五类正确性场景 ----------

#[test]
fn class_1_empty_input() {
    // 空输入：不压任何字段直接封口。
    let mut p = BitPacker::new();
    p.finish();
    assert_eq!(p.bytes(), &[] as &[u8]);
    assert_eq!(p.bit_len(), 0);
    assert_eq!(p.rejected(), 0);
    p.finish(); // 重复封口幂等
    assert_eq!(p.bytes().len(), 0);

    // 空缓冲解包器，声明位长再大也按容量截断为 0。
    let mut up = BitUnpacker::new(&[], 128);
    assert_eq!(up.remaining_bits(), 0);
    assert_eq!(up.pull(1), None);

    // 清空后同样是空输入语义。
    let mut p2 = BitPacker::new();
    assert!(p2.push(u64::MAX, 64));
    p2.clear();
    p2.finish();
    assert_eq!(p2.bytes(), &[] as &[u8]);
    assert_eq!(p2.bit_len(), 0);
}

#[test]
fn class_2_single_field_every_width() {
    for width in 1u32..=64 {
        for &value in &[0u64, bit_mask(width), (bit_mask(width) / 3) ^ 0xA5A5] {
            let value = value & bit_mask(width);
            roundtrip(&[(value, width)]);
        }
    }
}

#[test]
fn class_3_widths_incrementing_1_to_64() {
    // 逐位宽递增 1..=64（共 2080 位 = 260 字节），全部取最大值。
    let asc: Vec<(u64, u32)> = (1u32..=64).map(|w| (bit_mask(w), w)).collect();
    roundtrip(&asc);

    // 再验证递减序，覆盖反向混排。异或位取 (w-1)，严格落在位宽之内。
    let desc: Vec<(u64, u32)> = (1u32..=64)
        .rev()
        .map(|w| (bit_mask(w) ^ (1u64 << (w - 1)), w))
        .collect();
    roundtrip(&desc);
}

#[test]
fn class_4_scattered_bits_across_bytes() {
    // 跨字节散位：多组随机混排位宽，字段总数远超内联阈值，强制走堆升级路径。
    let mut rng = Rng(0xDEAD_BEEF_CAFE_BABE);
    for seed in 0..8u64 {
        rng.0 = rng.0.wrapping_add(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
        let count = 50 + (rng.next() % 400) as usize;
        let fields: Vec<(u64, u32)> = (0..count)
            .map(|_| {
                let w = rng.width();
                (rng.next() & bit_mask(w), w)
            })
            .collect();
        roundtrip(&fields);
    }
}

#[test]
fn class_5_finish_padding_is_zero() {
    // 封口补齐：总位数 1..=40，末尾不足一字节的低位必须补 0。
    for total in 1usize..=40 {
        let fields = vec![(bit_mask(total as u32), total as u32)];
        let bytes = roundtrip(&fields);
        assert_eq!(bytes.len(), total.div_ceil(8));
        if total % 8 != 0 {
            let pad = 8 - total % 8;
            let last = *bytes.last().unwrap();
            assert_eq!(
                last & ((1u8 << pad) - 1),
                0,
                "total={} 补齐位非 0：{:08b}",
                total,
                last
            );
        }
    }

    // 多字段混合后封口，补齐位同样为 0（累加器右侧空位天然为 0）。
    let fields: Vec<(u64, u32)> = vec![(0b101, 3), (0x1FF, 9), (1, 1), (0b1111, 4)];
    let bytes = roundtrip(&fields);
    let total_bits: u32 = fields.iter().map(|f| f.1).sum();
    if !total_bits.is_multiple_of(8) {
        let pad = 8 - (total_bits % 8);
        assert_eq!(bytes.last().unwrap() & ((1u8 << pad) - 1), 0);
    }
}

// ---------- 随机往返模糊 ----------

#[test]
fn randomized_roundtrip_fuzz() {
    let mut rng = Rng(0x1234_5678_9ABC_DEF0);
    for round in 0..120usize {
        rng.0 ^= round as u64;
        let count = (rng.next() % 250) as usize;
        let fields: Vec<(u64, u32)> = (0..count)
            .map(|_| {
                let w = 1 + (rng.next() % 64) as u32;
                (rng.next() & bit_mask(w), w)
            })
            .collect();
        roundtrip(&fields);

        // 预分配容量故意偏小，验证运行期扩容后结果仍然正确。
        let mut p = BitPacker::with_capacity(2);
        for &(v, w) in &fields {
            assert!(p.push(v, w));
        }
        p.finish();
        let (want, _) = naive_pack(&fields);
        assert_eq!(p.bytes().to_vec(), want);
    }
}

// ---------- 四类畸形输入 ----------

#[test]
fn malformed_inputs_never_crash_and_state_stays_consistent() {
    let mut rng = Rng(0x0F0F_F0F0_AAAA_5555);
    let mut p = BitPacker::new();
    // 用库自身计数器做差分，不手工镜像计数，避免测试与实现的记账漂移。
    let mut total_accepted = 0usize;
    let mut total_rejected = 0u64;
    let close_at = 700usize;
    let mut closed = false;

    for iter in 0..2000usize {
        if iter == close_at {
            p.finish();
            closed = true;
        }
        let kind = rng.next() % 10;
        let snapshot = p.bytes().to_vec();
        let snapshot_bits = p.bit_len();
        let before = p.rejected();
        let value = rng.next();

        // 封口后任何压入都必须被拒，与字段本身是否合法无关。
        let (ok, width) = if closed {
            (p.push(value, 1 + (rng.next() % 64) as u32), None)
        } else {
            match kind {
                // 零位宽。
                1 => (p.push(value, 0), Some(0u32)),
                // 超 64 位宽。
                2 => (p.push(value, 65 + (rng.next() % 1000) as u32), None),
                // 值超宽：取 1..=63 的位宽（64 位无法超宽），在掩码之外置位。
                3 => {
                    let w = 1 + (rng.next() % 63) as u32;
                    let too_wide = value & !bit_mask(w);
                    (p.push(bit_mask(w) | too_wide | 1, w), Some(w))
                }
                // 合法字段。
                _ => {
                    let w = 1 + (rng.next() % 64) as u32;
                    let v = rng.next() & bit_mask(w);
                    (p.push(v, w), Some(w))
                }
            }
        };

        let delta = p.rejected() - before;
        if ok {
            // 接受：拒绝计数不变，位长恰好增加该字段位宽。
            assert_eq!(delta, 0, "合法操作却增加了拒绝计数");
            let w = width.expect("接受的操作必须带位宽");
            assert_eq!(
                p.bit_len(),
                snapshot_bits + w as usize,
                "接受后位长增量不对"
            );
            total_accepted += 1;
        } else {
            // 拒绝：计数 +1，字节与位长原样不动，之后入口仍可用。
            assert_eq!(delta, 1, "拒绝操作未使计数恰好加 1");
            assert_eq!(p.bytes().to_vec(), snapshot, "拒绝操作改动了字节");
            assert_eq!(p.bit_len(), snapshot_bits, "拒绝操作改动了位长");
            total_rejected += 1;
        }
    }

    // 库的两个计数器应与差分累计完全一致。
    assert_eq!(p.rejected(), total_rejected);
    assert!(
        total_accepted > 0 && total_rejected > 0,
        "畸形/合法两类都应被覆盖到"
    );

    // 边界值：恰好放得下要接受，超出 1 要拒绝。
    let mut q = BitPacker::new();
    for w in 1u32..=63 {
        assert!(q.push(bit_mask(w), w), "width={} 最大值被拒", w);
        assert!(
            !q.push(bit_mask(w).wrapping_add(1), w),
            "width={} 超宽值未拒",
            w
        );
    }
    assert!(q.push(u64::MAX, 64));
    assert!(!q.push(0, 0));
    assert!(!q.push(u64::MAX, 65));
    assert!(!q.push(u64::MAX, 1000));
    q.finish();
    assert!(!q.push(1, 1));
    // 全程拒绝计数与位长自洽，封口后已有位流仍可完整解出。
    assert_eq!(q.rejected(), 63 + 3 + 1);
    let up = BitUnpacker::new(q.bytes(), q.bit_len());
    assert_eq!(up.remaining_bits(), q.bit_len());
}

// ---------- 八线程并发 ----------

fn build_field_list(n: usize, seed: u64) -> Vec<(u64, u32)> {
    let mut rng = Rng(seed);
    (0..n)
        .map(|_| {
            let w = rng.width();
            (rng.next() & bit_mask(w), w)
        })
        .collect()
}

#[test]
fn eight_threads_match_single_thread() {
    let fields = build_field_list(20_000, 0xABCD_1234_5678_9F01);

    // 单线程逐条参考结果。
    let mut reference = BitPacker::with_capacity(fields.len() * 8 + 8);
    for &(v, w) in &fields {
        assert!(reference.push(v, w));
    }
    reference.finish();
    let ref_bytes = reference.bytes().to_vec();
    let ref_bits = reference.bit_len();

    // 八个线程各自独立打包同一份字段，结果必须与单线程完全一致。
    let handles: Vec<_> = (0..8u32)
        .map(|t| {
            let fields = fields.clone();
            std::thread::spawn(move || {
                let mut p = BitPacker::with_capacity(fields.len() * 8 + 8);
                for &(v, w) in &fields {
                    assert!(p.push(v, w));
                }
                p.finish();
                assert_eq!(p.bit_len(), ref_bits);
                // 线程内就地往返，验证并发写出的位流可被正确还原。
                let mut up = BitUnpacker::new(p.bytes(), p.bit_len());
                for &(v, w) in &fields {
                    assert_eq!(up.pull(w), Some(v));
                }
                assert_eq!(up.remaining_bits(), 0);
                (t, p.bytes().to_vec())
            })
        })
        .collect();
    for h in handles {
        let (t, bytes) = h.join().expect("工作线程 panic");
        assert_eq!(bytes, ref_bytes, "线程 {} 打包结果与单线程不一致", t);
    }

    // 分片变体：8 个线程各打不相交分片，与主线程同分片参考逐字节比对，
    // 再按顺序解包所有分片，值必须与原字段逐条相等。
    let chunk = fields.len() / 8;
    let handles: Vec<_> = (0..8usize)
        .map(|t| {
            let slice: Vec<(u64, u32)> = fields[t * chunk..(t + 1) * chunk].to_vec();
            std::thread::spawn(move || {
                let mut p = BitPacker::new();
                for &(v, w) in &slice {
                    assert!(p.push(v, w));
                }
                p.finish();
                (t, p.bytes().to_vec(), p.bit_len())
            })
        })
        .collect();
    for h in handles {
        let (t, bytes, bits) = h.join().expect("分片线程 panic");
        let slice = &fields[t * chunk..(t + 1) * chunk];
        let (want, want_bits) = naive_pack(slice);
        assert_eq!(bytes, want, "分片 {} 字节不一致", t);
        assert_eq!(bits, want_bits);
        let mut up = BitUnpacker::new(&bytes, bits);
        for &(v, w) in slice {
            assert_eq!(up.pull(w), Some(v), "分片 {} 解包不一致", t);
        }
    }
}

#[test]
fn full_accumulator_64_corner_does_not_overflow() {
    // 回归：累加器恰好满 64 位后再压字段（含再压一个 64 位字段，rest=64），
    // debug 下曾因移位量等于 64 而 panic，这里锁定该边界。
    let cases: [Vec<u32>; 4] = [
        vec![64, 64],
        vec![32, 32, 64],
        vec![1, 63, 64],
        vec![8, 8, 8, 8, 8, 8, 8, 8, 64],
    ];
    for widths in &cases {
        let mut p = BitPacker::new();
        for &w in widths {
            assert!(p.push(bit_mask(w), w));
        }
        p.finish();
        let mut up = BitUnpacker::new(p.bytes(), p.bit_len());
        for &w in widths {
            assert_eq!(up.pull(w), Some(bit_mask(w)));
        }
        assert_eq!(up.remaining_bits(), 0);
    }
}

#[test]
fn packer_and_unpacker_are_send() {
    fn assert_send<T: Send>() {}
    assert_send::<BitPacker>();
    assert_send::<BitUnpacker<'static>>();
}

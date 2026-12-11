//! 性质测试：金标一致、与朴素逐位实现一致、非法字段被拒且不改位流、封口补零、解包边界。
use q25_bitfield_pack::{BitPacker, BitUnpacker};

fn bit_mask(width: u32) -> u64 {
    if width >= 64 {
        u64::MAX
    } else {
        (1u64 << width) - 1
    }
}

fn naive_pack(fields: &[(u64, u32)]) -> (Vec<u8>, usize) {
    let mut bits: Vec<u8> = Vec::new();
    for &(value, width) in fields {
        let mut k = width;
        while k > 0 {
            k -= 1;
            bits.push(((value >> k) & 1) as u8);
        }
    }
    let mut out = vec![0u8; (bits.len() + 7) / 8];
    let mut i = 0;
    while i < bits.len() {
        if bits[i] == 1 {
            out[i / 8] |= 1u8 << (7 - (i % 8));
        }
        i += 1;
    }
    (out, bits.len())
}

#[test]
fn golden_rows_match() {
    let text = include_str!("gold_hex.txt");
    let mut rows = 0;
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let toks: Vec<&str> = line.split_whitespace().collect();
        let n: usize = toks[0].parse().unwrap();
        let mut widths = Vec::with_capacity(n);
        let mut values = Vec::with_capacity(n);
        for k in 0..n {
            widths.push(toks[1 + k].parse::<u32>().unwrap());
            values.push(toks[1 + n + k].parse::<u64>().unwrap());
        }
        let mut packer = BitPacker::new();
        let mut want_bits = 0usize;
        for k in 0..n {
            assert!(packer.push(values[k], widths[k]), "金标行字段压入失败：{}", line);
            want_bits += widths[k] as usize;
        }
        packer.finish();

        let hex = toks[1 + 2 * n];
        let mut want = Vec::new();
        let bytes = hex.as_bytes();
        let mut i = 0;
        while i + 1 < bytes.len() {
            let hi = (bytes[i] as char).to_digit(16).unwrap() as u8;
            let lo = (bytes[i + 1] as char).to_digit(16).unwrap() as u8;
            want.push(hi * 16 + lo);
            i += 2;
        }
        assert_eq!(packer.bytes().to_vec(), want, "金标行字节不一致：{}", line);
        assert_eq!(packer.bit_len(), want_bits, "位长不一致：{}", line);

        let mut up = BitUnpacker::new(packer.bytes(), packer.bit_len());
        for k in 0..n {
            assert_eq!(up.pull(widths[k]), Some(values[k]), "金标行解包不一致：{}", line);
        }
        assert_eq!(up.pull(1), None, "金标行解包多出字段：{}", line);
        rows += 1;
    }
    assert!(rows >= 8, "金标行数不足：{}", rows);
}

#[test]
fn matches_naive_bit_by_bit() {
    let mut state = 0x243F_6A88_85A3_08D3u64;
    let mut next = || {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        state
    };
    for round in 0..40usize {
        let count = 1 + (round % 17);
        let mut fields = Vec::with_capacity(count);
        for _ in 0..count {
            let width = 1 + ((next() >> 11) % 64) as u32;
            let raw = next();
            let value = raw & bit_mask(width);
            fields.push((value, width));
        }
        let (want, want_bits) = naive_pack(&fields);
        let mut packer = BitPacker::new();
        for &(value, width) in &fields {
            assert!(packer.push(value, width));
        }
        packer.finish();
        assert_eq!(packer.bytes().to_vec(), want, "round={} 与朴素实现不一致", round);
        assert_eq!(packer.bit_len(), want_bits, "round={} 位长不一致", round);
        let mut up = BitUnpacker::new(packer.bytes(), packer.bit_len());
        for &(value, width) in &fields {
            assert_eq!(up.pull(width), Some(value), "round={} 解包不一致", round);
        }
    }
}

#[test]
fn rejected_fields_leave_stream_unchanged() {
    let mut packer = BitPacker::new();
    assert!(packer.push(0x5, 3));
    assert!(packer.push(0x1FF, 9));
    let before = packer.bytes().to_vec();
    let bits = packer.bit_len();
    assert!(!packer.push(0x8, 3), "超宽字段未被拒绝");
    assert!(!packer.push(0, 0), "零位宽未被拒绝");
    assert!(!packer.push(1, 65), "位宽 65 未被拒绝");
    assert!(!packer.push(1, 200), "位宽 200 未被拒绝");
    assert_eq!(packer.rejected(), 4, "拒绝计数不正确");
    assert_eq!(packer.bit_len(), bits, "被拒绝的字段改动了位长");
    assert_eq!(packer.bytes().to_vec(), before, "被拒绝的字段改动了字节");
    assert!(packer.push(0x7, 3), "拒绝之后入口不可用");
    assert_eq!(packer.bit_len(), bits + 3);
}

#[test]
fn finish_pads_with_zeros_and_closes() {
    let mut packer = BitPacker::new();
    assert!(packer.push(0b10101, 5));
    packer.finish();
    assert_eq!(packer.bytes().to_vec(), vec![0b1010_1000u8], "末尾没有补齐到整字节");
    assert_eq!(packer.bit_len(), 5, "bit_len 不应包含补齐位");
    assert_eq!(packer.bytes().len(), 1);
    assert!(!packer.push(1, 1), "封口后仍接受字段");
    assert_eq!(packer.rejected(), 1);
    packer.finish();
    assert_eq!(packer.bytes().len(), 1, "重复封口改变了字节");
}

#[test]
fn clear_resets_everything() {
    let mut packer = BitPacker::new();
    assert!(packer.push(u64::MAX, 64));
    assert!(!packer.push(2, 1));
    packer.finish();
    packer.clear();
    assert_eq!(packer.bit_len(), 0);
    assert_eq!(packer.bytes().len(), 0);
    assert_eq!(packer.rejected(), 0);
    assert!(packer.push(0b11, 2), "清空之后入口不可用");
    packer.finish();
    assert_eq!(packer.bytes().to_vec(), vec![0b1100_0000u8]);
}

#[test]
fn unpacker_boundaries_and_wide_fields() {
    let fields = [(3u64, 3u32), (0x15, 5), (u64::MAX, 64), (1, 1), (0x1ABC, 13)];
    let mut packer = BitPacker::new();
    for &(value, width) in &fields {
        assert!(packer.push(value, width));
    }
    packer.finish();
    let total = packer.bit_len();
    assert_eq!(total, 3 + 5 + 64 + 1 + 13);

    let mut up = BitUnpacker::new(packer.bytes(), total);
    assert_eq!(up.remaining_bits(), total);
    for &(value, width) in &fields {
        assert_eq!(up.pull(width), Some(value));
    }
    assert_eq!(up.remaining_bits(), 0);
    assert_eq!(up.pull(1), None, "耗尽后仍能取位");
    assert_eq!(up.pull(0), None, "零位宽未被拒绝");
    assert_eq!(up.pull(65), None, "位宽 65 未被拒绝");

    let mut up2 = BitUnpacker::new(packer.bytes(), 9);
    assert_eq!(up2.pull(10), None, "剩余位不足时仍返回数值");
    assert_eq!(up2.remaining_bits(), 9, "失败取位移动了读取位置");
    assert_eq!(up2.pull(2), Some(1));

    let capacity = packer.bytes().len() * 8;
    let up3 = BitUnpacker::new(packer.bytes(), capacity + 4096);
    assert_eq!(up3.remaining_bits(), capacity, "位长未按缓冲区容量截断");
}

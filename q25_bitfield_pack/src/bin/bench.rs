//! 指标打印：打包与解包吞吐、处理期间堆分配次数。
use std::alloc::{GlobalAlloc, Layout, System};
use std::hint::black_box;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use q25_bitfield_pack::{BitPacker, BitUnpacker};

struct Counting;

static ALLOCS: AtomicUsize = AtomicUsize::new(0);

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        ALLOCS.fetch_add(1, Ordering::Relaxed);
        System.alloc(layout)
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout)
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        ALLOCS.fetch_add(1, Ordering::Relaxed);
        System.realloc(ptr, layout, new_size)
    }
}

#[global_allocator]
static GLOBAL: Counting = Counting;

const FIELDS: usize = 1 << 24;
const WIDTH: u32 = 32;
const MIN_GBPS: f64 = 0.8;

fn field_value(i: usize) -> u64 {
    let x = (i as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
    (x ^ (x >> 29)) & 0xFFFF_FFFF
}

fn main() {
    let total_bits = FIELDS * WIDTH as usize;
    let total_bytes = total_bits / 8;
    let mut packer = BitPacker::with_capacity(total_bytes + 8);

    let mut expected = 0u64;
    let mut i = 0;
    while i < FIELDS {
        expected ^= field_value(i);
        i += 1;
    }

    let before_pack = ALLOCS.load(Ordering::Relaxed);
    let start = Instant::now();
    i = 0;
    while i < FIELDS {
        if !packer.push(black_box(field_value(i)), WIDTH) {
            panic!("字段 {} 被拒绝", i);
        }
        i += 1;
    }
    let pack_elapsed = start.elapsed();
    let pack_allocs = ALLOCS.load(Ordering::Relaxed) - before_pack;
    packer.finish();

    assert_eq!(packer.bit_len(), total_bits, "位长不等于字段位宽之和");
    assert_eq!(packer.bytes().len(), total_bytes, "字节数与位长不匹配");
    assert_eq!(packer.rejected(), 0, "合法字段被拒绝");

    let mut unpacker = BitUnpacker::new(packer.bytes(), packer.bit_len());
    let before_unpack = ALLOCS.load(Ordering::Relaxed);
    let start = Instant::now();
    let mut got = 0u64;
    let mut k = 0;
    while k < FIELDS {
        match unpacker.pull(WIDTH) {
            Some(v) => got ^= v,
            None => panic!("解包在 {} 处提前耗尽", k),
        }
        k += 1;
    }
    let unpack_elapsed = start.elapsed();
    let unpack_allocs = ALLOCS.load(Ordering::Relaxed) - before_unpack;

    assert_eq!(unpacker.remaining_bits(), 0, "解包后仍有剩余位");
    assert_eq!(got, expected, "解包结果与打包值不一致");

    let pack_gbps = total_bytes as f64 / pack_elapsed.as_secs_f64() / 1e9;
    let unpack_gbps = total_bytes as f64 / unpack_elapsed.as_secs_f64() / 1e9;

    std::println!("fields={} bytes={}", FIELDS, total_bytes);
    std::println!("pack_allocs={} unpack_allocs={}", pack_allocs, unpack_allocs);
    std::println!("pack_throughput={:.2} GB/s", pack_gbps);
    std::println!("unpack_throughput={:.2} GB/s", unpack_gbps);

    assert_eq!(pack_allocs, 0, "打包期间出现 {} 次堆分配", pack_allocs);
    assert_eq!(unpack_allocs, 0, "解包期间出现 {} 次堆分配", unpack_allocs);
    assert!(pack_gbps >= MIN_GBPS, "打包吞吐 {:.2} GB/s 低于 {} GB/s", pack_gbps, MIN_GBPS);
    assert!(unpack_gbps >= MIN_GBPS, "解包吞吐 {:.2} GB/s 低于 {} GB/s", unpack_gbps, MIN_GBPS);
}

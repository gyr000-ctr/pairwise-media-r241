use std::time::Instant;

use q25_bitrev::{baseline, measure, scan};

fn column(width: usize, count: usize, scale: f64, mut value: impl FnMut(usize) -> u64) -> Vec<u8> {
    let mut out = Vec::with_capacity(24 + (count * width + 7) / 8);
    out.extend_from_slice(&(count as u32).to_le_bytes());
    out.extend_from_slice(&(width as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&scale.to_le_bytes());
    let need = (count * width + 7) / 8;
    let mut body = vec![0u8; need];
    for i in 0..count {
        let v = value(i);
        for b in 0..width {
            if (v >> b) & 1 == 1 {
                let bit = i * width + b;
                body[bit / 8] |= 1u8 << (bit % 8);
            }
        }
    }
    out.extend_from_slice(&body);
    out
}

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn main() {
    let count = 1usize << 17;
    let mut st = 29u64 | 1;
    let d = column(21, count, 0.25, |_i| xorshift(&mut st) & 0x1F_FFFF);

    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    for _ in 0..3 {
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        std::hint::black_box(rep);
    }
    println!(
        "bitrev bytes={} values={} base_ms={:.3} scan_ms={:.3} ns_per_value={:.2}",
        d.len(),
        count,
        tb * 1e3,
        tn * 1e3,
        tn * 1e9 / count as f64
    );
    println!(
        "bitrev ratio={:.2}x peak_extra={} B allocs={} sum_before={:.17e} sum_after={:.17e} fixed={}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        base.sum_before,
        base.sum_after,
        base.fixed
    );
}

use std::time::Instant;

use q25_bitrev::{baseline, measure, scan, Code, Report, MAX_COUNT};

// ---- 造列（只给测试与基准脚本用） ----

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

fn flip(v: u64, width: usize) -> u64 {
    let mut out = 0u64;
    for b in 0..width {
        if (v >> b) & 1 == 1 {
            out |= 1u64 << (width - 1 - b);
        }
    }
    out
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same(a: Report, b: Report, tag: &str) {
    assert_eq!(a.values, b.values, "{} 取值个数不一致", tag);
    assert_eq!(a.min, b.min, "{} 反转后最小值不一致", tag);
    assert_eq!(a.max, b.max, "{} 反转后最大值不一致", tag);
    assert_eq!(a.digest, b.digest, "{} 反转后异或不一致", tag);
    assert_eq!(a.fixed, b.fixed, "{} 原位个数不一致", tag);
    assert_eq!(a.skipped, b.skipped, "{} 跳过字节数不一致", tag);
    assert!(close(a.sum_before, b.sum_before), "{} 反转前合计 {} 与 {} 不一致", tag, a.sum_before, b.sum_before);
    assert!(close(a.sum_after, b.sum_after), "{} 反转后合计 {} 与 {} 不一致", tag, a.sum_after, b.sum_after);
}

fn code_of(data: &[u8]) -> u32 {
    match scan(data) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

// ---- 一、空列与单值 ----

#[test]
fn empty_and_single() {
    let empty = column(8, 0, 2.0, |_i| 0);
    let got = scan(&empty).unwrap();
    assert_eq!(got.values, 0);
    assert_eq!(got.min, 0);
    assert_eq!(got.max, 0);
    assert_eq!(got.sum_before, 0.0);
    assert_eq!(got.sum_after, 0.0);
    same(got, baseline(&empty).unwrap(), "空列");

    let one = column(5, 1, 3.0, |_i| 17);
    let got = scan(&one).unwrap();
    assert_eq!(got.values, 1);
    assert_eq!(got.max, flip(17, 5));
    assert_eq!(got.min, flip(17, 5));
    assert!(close(got.sum_before, 51.0), "单值反转前合计 {}", got.sum_before);
    assert!(close(got.sum_after, (flip(17, 5) as f64) * 3.0), "单值反转后合计 {}", got.sum_after);
    same(got, baseline(&one).unwrap(), "单值");
}

// ---- 二、位宽矩阵 ----

#[test]
fn widths_cover_all() {
    for width in 1..=32usize {
        let mask: u64 = (1u64 << width) - 1;
        for count in [1usize, 7, 63, 64, 65, 1000] {
            let mut st = (width as u64 * 7919 + count as u64) | 1;
            let d = column(width, count, 0.5, |_i| xorshift(&mut st) & mask);
            let got = scan(&d).unwrap();
            same(got, baseline(&d).unwrap(), &format!("位宽 {} 个数 {}", width, count));
            assert!(got.min <= got.max, "位宽 {} 最小大于最大", width);
            assert!(got.max <= mask, "位宽 {} 反转后取值越界", width);
        }
    }
}

// ---- 三、全零与全满：位序反转后不变 ----

#[test]
fn all_zero_and_all_max() {
    for width in [1usize, 3, 8, 17, 32] {
        let mask: u64 = (1u64 << width) - 1;
        let zero = column(width, 777, 1.0, |_i| 0);
        let got = scan(&zero).unwrap();
        assert_eq!(got.values, 777);
        assert_eq!(got.min, 0);
        assert_eq!(got.max, 0);
        assert_eq!(got.fixed, 777);
        assert_eq!(got.sum_after, 0.0);
        same(got, baseline(&zero).unwrap(), "全零");

        let full = column(width, 777, 1.0, |_i| mask);
        let got = scan(&full).unwrap();
        assert_eq!(got.min, mask);
        assert_eq!(got.max, mask);
        assert_eq!(got.fixed, 777);
        assert!(close(got.sum_before, got.sum_after), "全满反转前后合计不同");
        same(got, baseline(&full).unwrap(), "全满");
    }
}

// ---- 四、位序反转两次回到原值 ----

#[test]
fn reversal_is_involutive() {
    for width in [1usize, 2, 5, 13, 21, 32] {
        let mask: u64 = (1u64 << width) - 1;
        let count = 4096usize;
        let mut st = (width as u64 * 104729) | 1;
        let mut vals = Vec::with_capacity(count);
        for _ in 0..count {
            vals.push(xorshift(&mut st) & mask);
        }
        let once = column(width, count, 0.75, |i| vals[i]);
        let twice = column(width, count, 0.75, |i| flip(vals[i], width));
        let a = scan(&once).unwrap();
        let b = scan(&twice).unwrap();
        assert_eq!(a.values, b.values);
        assert!(close(a.sum_before, b.sum_after), "位宽 {} 反转两次合计对不上", width);
        assert!(close(a.sum_after, b.sum_before), "位宽 {} 反转两次合计对不上", width);
        assert_eq!(a.fixed, b.fixed, "位宽 {} 反转两次原位个数不一致", width);
        same(b, baseline(&twice).unwrap(), &format!("位宽 {} 反转两次", width));
    }
}

// ---- 五、错误码 ----

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::CountTooLarge as u32, 40001);
    assert_eq!(Code::HeaderTooShort as u32, 40002);
    assert_eq!(Code::BadWidth as u32, 40003);
    assert_eq!(Code::FlagsNotZero as u32, 40004);
    assert_eq!(Code::ReservedNotZero as u32, 40005);
    assert_eq!(Code::PayloadTooShort as u32, 40006);

    assert_eq!(code_of(&[]), 40002);
    assert_eq!(code_of(&[0u8; 23]), 40002);

    let good = column(8, 16, 1.0, |i| i as u64);
    let mut over = good.clone();
    over[0..4].copy_from_slice(&((MAX_COUNT as u32) + 1).to_le_bytes());
    assert_eq!(code_of(&over), 40001);

    let mut w0 = good.clone();
    w0[4..8].copy_from_slice(&0u32.to_le_bytes());
    assert_eq!(code_of(&w0), 40003);

    let mut w33 = good.clone();
    w33[4..8].copy_from_slice(&33u32.to_le_bytes());
    assert_eq!(code_of(&w33), 40003);

    let mut flags = good.clone();
    flags[8] = 1;
    assert_eq!(code_of(&flags), 40004);

    let mut res = good.clone();
    res[12] = 1;
    assert_eq!(code_of(&res), 40005);

    let short = &good[..good.len() - 1];
    assert_eq!(code_of(short), 40006);

    // 坏块之后同一入口仍可用
    assert_eq!(scan(&good).unwrap().values, 16);
    same(scan(&good).unwrap(), baseline(&good).unwrap(), "坏块之后复算");
}

// ---- 六、精度 ----

#[test]
fn precision_on_pathological_scales() {
    let count = 65536usize;
    let mask = u32::MAX as u64;
    for scale in [1e150f64, 5e-324, 1e-300, -3.5e120] {
        let mut st = 12345u64;
        let d = column(32, count, scale, |_i| xorshift(&mut st) & mask);
        let got = scan(&d).unwrap();
        let mut exact_before: u128 = 0;
        let mut exact_after: u128 = 0;
        let mut st2 = 12345u64;
        for _ in 0..count {
            let v = xorshift(&mut st2) & mask;
            exact_before += v as u128;
            exact_after += flip(v, 32) as u128;
        }
        let want_before = (exact_before as f64) * scale;
        let want_after = (exact_after as f64) * scale;
        assert_eq!(got.values, count as u64);
        assert!(close(got.sum_before, want_before), "尺度 {} 反转前合计 {} 与精确参照 {} 不一致", scale, got.sum_before, want_before);
        assert!(close(got.sum_after, want_after), "尺度 {} 反转后合计 {} 与精确参照 {} 不一致", scale, got.sum_after, want_after);
        same(got, baseline(&d).unwrap(), &format!("尺度 {}", scale));
    }
}

// ---- 七、资源：单次调用零堆分配 ----

#[test]
fn zero_heap_allocation() {
    let small = column(13, 4096, 1.0, |i| i as u64);
    let big = column(13, 1 << 20, 1.0, |i| i as u64);
    let (r0, m0) = measure(|| scan(&small).unwrap());
    assert_eq!(r0.values, 4096);
    assert_eq!(m0.allocs, 0, "小列堆分配次数 {} 不是 0", m0.allocs);
    assert_eq!(m0.peak, 0, "小列分配峰值 {} 不是 0", m0.peak);
    let (r1, m1) = measure(|| scan(&big).unwrap());
    assert_eq!(r1.values, 1 << 20);
    assert_eq!(m1.allocs, 0, "大列堆分配次数 {} 不是 0", m1.allocs);
    assert_eq!(m1.peak, 0, "大列分配峰值 {} 不是 0", m1.peak);
}

// ---- 八、吞吐：同一份列数据上比现状实现快 20 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let d = column(21, 1 << 17, 0.25, |i| (i as u64 * 2654435761) & 0x1F_FFFF);
    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut tn = f64::INFINITY;
    let mut got = base;
    for _ in 0..3 {
        let t0 = Instant::now();
        got = scan(&d).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
    }
    same(got, base, "性能档");
    assert!(got.values > 1000, "性能档取值太少");
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 20.0,
        "加速比 {:.2}x 未到 20x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 九、规模矩阵：约 4 KB / 1 MB / 4 MB 三档 ----

#[test]
fn size_matrix() {
    for (name, width, count) in [
        ("4KB", 16usize, 2048usize),
        ("1MB", 16, 524_288),
        ("4MB", 32, 1_048_576),
    ] {
        let d = column(width, count, 0.5, |i| (i as u64 * 3) & 0xFFFF);
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        assert_eq!(rep.values, count as u64, "{} 档取值个数不对", name);
        assert_eq!(mem.allocs, 0, "{} 档堆分配次数 {} 不是 0", name, mem.allocs);
        assert_eq!(mem.peak, 0, "{} 档分配峰值 {} 不是 0", name, mem.peak);
        assert!(dt < 0.05, "{} 档单次调用耗时 {:.3} ms 过长", name, dt * 1e3);
        same(rep, baseline(&d).unwrap(), name);
        println!(
            "{} bytes={} values={} rate={:.3} Gvalue/s allocs={} peak={}",
            name,
            d.len(),
            rep.values,
            (count as f64 / dt) / 1e9,
            mem.allocs,
            mem.peak
        );
    }
}

// ---- 十、尾部多余字节与反复交错重放 ----

#[test]
fn tail_bytes_ignored_and_replay() {
    let base = column(11, 5000, 0.75, |i| (i as u64 * 37) & 0x7FF);
    let want = scan(&base).unwrap();
    for extra in [1usize, 2, 3, 5, 7] {
        let mut d = base.clone();
        d.extend(std::iter::repeat(0xABu8).take(extra));
        let got = scan(&d).unwrap();
        assert_eq!(got.values, want.values, "尾部 {} 字节后取值个数变了", extra);
        assert_eq!(got.min, want.min);
        assert_eq!(got.max, want.max);
        assert_eq!(got.fixed, want.fixed);
        assert!(close(got.sum_before, want.sum_before), "尾部 {} 字节后合计变了", extra);
        assert!(close(got.sum_after, want.sum_after), "尾部 {} 字节后合计变了", extra);
        assert_eq!(got.skipped, extra as u64, "尾部 {} 字节的跳过计数不对", extra);
    }
    // 反复交错重放：与其它列穿插调用后结果不变
    let other = column(7, 321, 1.5, |i| (i as u64) & 0x7F);
    let mut first = Some(want);
    for _ in 0..3 {
        let _ = scan(&other).unwrap();
        let got = scan(&base).unwrap();
        same(got, first.unwrap(), "交错重放");
        first = Some(got);
    }
}

// ---- 十一、并发 ----


#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4u64)
        .map(|k| column(19, 1 << 16, 0.25 + k as f64, |i| (i as u64 * 7 + k) & 0x7FFFF))
        .collect();
    let single: Vec<Report> = blocks.iter().map(|d| scan(d).unwrap()).collect();
    let results: Vec<Vec<Report>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    got.push(scan(&blocks[(k + r) % blocks.len()]).unwrap());
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, rep) in got.iter().enumerate() {
            same(*rep, single[(k + r) % single.len()], &format!("线程 {}", k));
        }
    }
    for (d, exp) in blocks.iter().zip(single.iter()) {
        same(scan(d).unwrap(), *exp, "并发后复算");
    }
}
// ---- 十二、只读金标：按种子列预先算出的期望值（二进制金标，不含可读源码） ----

const VECTORS: &[(usize, usize, u64, u64, u8)] = &[
    // (位宽, 取值个数, 尺度位模式, 种子, 尾部多余字节数)
    (1, 0, 0x3FF0000000000000, 1, 0),
    (1, 1000, 0x3FF0000000000000, 3, 0),
    (5, 7, 0x5F138D352E5096AF, 5, 2),
    (13, 4096, 0x0000000000000001, 7, 3),
    (21, 64, 0xD8F5AFBF6DCC2DA5, 9, 1),
    (32, 1000, 0x01A56E1FC2F8F359, 11, 7),
    (17, 1, 0x4004000000000000, 13, 0),
    (32, 65536, 0x3FD0000000000000, 17, 0),
];

const GOLDEN: &str = include_str!("golden.b64");

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::new();
    let mut acc: u32 = 0;
    let mut bits: u32 = 0;
    for line in text.lines() {
        if line.trim_start().starts_with('#') {
            continue;
        }
        for c in line.bytes() {
            let v = match c {
                b'A'..=b'Z' => c - b'A',
                b'a'..=b'z' => c - b'a' + 26,
                b'0'..=b'9' => c - b'0' + 52,
                b'+' => 62,
                b'/' => 63,
                _ => continue,
            } as u32;
            acc = (acc << 6) | v;
            bits += 6;
            if bits >= 8 {
                bits -= 8;
                out.push((acc >> bits) as u8);
                acc &= if bits == 0 { 0 } else { (1u32 << bits) - 1 };
            }
        }
    }
    out
}

fn u64_at(blob: &[u8], off: usize) -> u64 {
    let mut b = [0u8; 8];
    b.copy_from_slice(&blob[off..off + 8]);
    u64::from_le_bytes(b)
}

fn f64_at(blob: &[u8], off: usize) -> f64 {
    f64::from_bits(u64_at(blob, off))
}

#[test]
fn golden_vectors_from_seeded_columns() {
    let blob = b64_decode(GOLDEN);
    assert_eq!(&blob[0..4], b"BRV1", "金标数据标识不符");
    let mut n = [0u8; 4];
    n.copy_from_slice(&blob[4..8]);
    let groups = u32::from_le_bytes(n) as usize;
    assert_eq!(groups, VECTORS.len(), "金标组数与向量表不符");
    for (k, &(width, count, bits, seed, tail)) in VECTORS.iter().enumerate() {
        let scale = f64::from_bits(bits);
        let mask: u64 = if width >= 64 { u64::MAX } else { (1u64 << width) - 1 };
        let mut st = seed;
        let mut d = column(width, count, scale, |_i| xorshift(&mut st) & mask);
        d.extend(std::iter::repeat(0xABu8).take(tail as usize));
        let got = scan(&d).expect("金标向量不应报错");
        let off = 8 + k * 56;
        assert_eq!(got.values, count as u64, "第 {} 组取值个数不符", k);
        assert_eq!(got.min, u64_at(&blob, off), "第 {} 组反转后最小值不符", k);
        assert_eq!(got.max, u64_at(&blob, off + 8), "第 {} 组反转后最大值不符", k);
        assert!(
            close(got.sum_before, f64_at(&blob, off + 16)),
            "第 {} 组反转前合计 {} 与金标 {} 不一致",
            k,
            got.sum_before,
            f64_at(&blob, off + 16)
        );
        assert!(
            close(got.sum_after, f64_at(&blob, off + 24)),
            "第 {} 组反转后合计 {} 与金标 {} 不一致",
            k,
            got.sum_after,
            f64_at(&blob, off + 24)
        );
        assert_eq!(got.digest, u64_at(&blob, off + 32), "第 {} 组反转后异或不符", k);
        assert_eq!(got.fixed, u64_at(&blob, off + 40), "第 {} 组原位个数不符", k);
        assert_eq!(got.skipped, u64_at(&blob, off + 48), "第 {} 组跳过字节不符", k);
        same(got, baseline(&d).unwrap(), &format!("金标第 {} 组", k));
    }
}

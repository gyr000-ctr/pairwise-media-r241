//! 位打包列的位序反转统计：现状实现与待提速的高频调用段入口。
//!
//! 头 24 字节（全部小端）：取值个数 u32、位宽 u32、标志 u32、保留字段 u32、尺度 f64。
//! 载荷：每个取值 width 位，低位在前连续打包；最后一个字节里超出取值个数的尾位忽略。
//! 尾部多余字节属于跳过型，忽略并计入 skipped。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 头部声明的取值个数超过 1048576。
    CountTooLarge = 40001,
    /// 头部不足 24 字节。
    HeaderTooShort = 40002,
    /// 位宽不在 1..=32。
    BadWidth = 40003,
    /// 标志字段非零。
    FlagsNotZero = 40004,
    /// 保留字段非零。
    ReservedNotZero = 40005,
    /// 载荷字节数少于声明所需。
    PayloadTooShort = 40006,
}

/// 统计结果：反转前后两套取值与位序对照。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub values: u64,
    pub min: u64,
    pub max: u64,
    pub sum_before: f64,
    pub sum_after: f64,
    pub digest: u64,
    pub fixed: u64,
    pub skipped: u64,
}

pub const MAX_COUNT: usize = 1_048_576;

fn header(data: &[u8]) -> Result<(usize, usize, f64, usize), Code> {
    if data.len() < 24 {
        return Err(Code::HeaderTooShort);
    }
    let count = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let width = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let flags = u32::from_le_bytes([data[8], data[9], data[10], data[11]]);
    let reserved = u32::from_le_bytes([data[12], data[13], data[14], data[15]]);
    let scale = f64::from_le_bytes([
        data[16], data[17], data[18], data[19], data[20], data[21], data[22], data[23],
    ]);
    if count > MAX_COUNT {
        return Err(Code::CountTooLarge);
    }
    if flags != 0 {
        return Err(Code::FlagsNotZero);
    }
    if reserved != 0 {
        return Err(Code::ReservedNotZero);
    }
    if width < 1 || width > 32 {
        return Err(Code::BadWidth);
    }
    let need = (count * width + 7) / 8;
    if data.len() - 24 < need {
        return Err(Code::PayloadTooShort);
    }
    Ok((count, width, scale, need))
}

fn kahan(acc: &mut f64, comp: &mut f64, x: f64) {
    let t = *acc + x;
    if acc.abs() >= x.abs() {
        *comp += (*acc - t) + x;
    } else {
        *comp += (x - t) + *acc;
    }
    *acc = t;
}

fn empty_report(skipped: u64) -> Report {
    Report {
        values: 0,
        min: 0,
        max: 0,
        sum_before: 0.0,
        sum_after: 0.0,
        digest: 0,
        fixed: 0,
        skipped,
    }
}

/// 现状实现：先把载荷逐位展开成一张表，再逐值摊成原序与反序两张位表，最后逐值折叠求和。
pub fn baseline(data: &[u8]) -> Result<Report, Code> {
    let (count, width, scale, need) = header(data)?;
    let body = &data[24..24 + need];
    let skipped = (data.len() - 24 - need) as u64;
    let mut flat: Vec<u8> = Vec::with_capacity(count * width);
    for bit in 0..count * width {
        flat.push((body[bit / 8] >> (bit % 8)) & 1);
    }
    let mut grid: Vec<Vec<u8>> = Vec::with_capacity(count);
    let mut flipped: Vec<Vec<u8>> = Vec::with_capacity(count);
    for i in 0..count {
        let mut row: Vec<u8> = Vec::with_capacity(width);
        for b in 0..width {
            row.push(flat[i * width + b]);
        }
        let mut rev: Vec<u8> = Vec::with_capacity(width);
        for b in 0..width {
            rev.push(row[width - 1 - b]);
        }
        grid.push(row);
        flipped.push(rev);
    }
    let mut rep = empty_report(skipped);
    let mut tb = 0.0f64;
    let mut cb = 0.0f64;
    let mut ta = 0.0f64;
    let mut ca = 0.0f64;
    let mut minv = u64::MAX;
    let mut maxv = 0u64;
    for i in 0..count {
        let mut v: u64 = 0;
        for (b, bit) in grid[i].iter().enumerate() {
            v |= (*bit as u64) << b;
        }
        let mut rv: u64 = 0;
        for b in 0..width {
            rv |= (flipped[i][b] as u64) << b;
        }
        if rv < minv {
            minv = rv;
        }
        if rv > maxv {
            maxv = rv;
        }
        if rv == v {
            rep.fixed += 1;
        }
        rep.values += 1;
        rep.digest ^= rv;
        kahan(&mut tb, &mut cb, (v as f64) * scale);
        kahan(&mut ta, &mut ca, (rv as f64) * scale);
    }
    rep.sum_before = tb + cb;
    rep.sum_after = ta + ca;
    if count == 0 {
        rep.min = 0;
        rep.max = 0;
    } else {
        rep.min = minv;
        rep.max = maxv;
    }
    Ok(rep)
}

// ---- 待实现 ----

/// 返回取值个数、反转后最小值与最大值、反转前后取值之和、反转后取值异或、
/// 位序反转后与原值相同的个数与跳过字节数；错误码见 Code。
/// 取值个数为 0 时 min/max 与两个合计均为 0。
///
/// 实现：直接对打包载荷做无分配的顺序扫描。每个取值从当前比特偏移处
/// 一次读入 8 字节（越过载荷末尾时退化为栈上零填充拷贝），右移后按位宽
/// 截断，再用 `reverse_bits` 得到位序反转值；合计用 `u128` 精确累加整数，
/// 最后只做一次 `f64 * scale`，避免逐值浮点误差累积。
pub fn scan(data: &[u8]) -> Result<Report, Code> {
    let (count, width, scale, need) = header(data)?;
    let body = &data[24..24 + need];
    let skipped = (data.len() - 24 - need) as u64;

    let mask: u64 = if width == 32 { u32::MAX as u64 } else { (1u64 << width) - 1 };
    let shift_out = 32 - width as u32;

    let mut minv = u64::MAX;
    let mut maxv = 0u64;
    let mut digest = 0u64;
    let mut fixed = 0u64;
    let mut sum_before: u128 = 0;
    let mut sum_after: u128 = 0;

    let blen = body.len();
    for i in 0..count {
        let start = i * width;
        let byte = start >> 3;
        let shift = (start & 7) as u32;
        let chunk = if byte + 8 <= blen {
            let mut b = [0u8; 8];
            b.copy_from_slice(&body[byte..byte + 8]);
            u64::from_le_bytes(b)
        } else {
            // 末尾不足 8 字节：栈上复制剩余字节并零填充。
            let mut b = [0u8; 8];
            let rem = blen - byte;
            b[..rem].copy_from_slice(&body[byte..]);
            u64::from_le_bytes(b)
        };
        let v = (chunk >> shift) & mask;
        let rv = ((v as u32).reverse_bits() as u64) >> shift_out;

        if rv < minv {
            minv = rv;
        }
        if rv > maxv {
            maxv = rv;
        }
        digest ^= rv;
        if rv == v {
            fixed += 1;
        }
        sum_before += v as u128;
        sum_after += rv as u128;
    }

    let (min, max) = if count == 0 { (0, 0) } else { (minv, maxv) };
    let (sb, sa) = if count == 0 {
        (0.0, 0.0)
    } else {
        ((sum_before as f64) * scale, (sum_after as f64) * scale)
    };

    Ok(Report {
        values: count as u64,
        min,
        max,
        sum_before: sb,
        sum_after: sa,
        digest,
        fixed,
        skipped,
    })
}

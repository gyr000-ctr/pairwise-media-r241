
import time

import cases
import core


def main():
    for case in ("one", "fixed", "var", "zeroval", "masked", "mixed", "replay",
                 "cancel", "subnormal"):
        blob, nrec, nval = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.merge(blob)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d records=%d values=%d skipped=%d alloc=%d ms=%.3f "
              "total=%.17g maxrec=%.17g"
              % (case, len(blob), got["records"], got["n"], got["skipped"],
                 st["alloc"], dt, got["total"], got["max_abs_record"]))
    blob, nrec, nval = cases.stream("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.merge(blob)
        dt = time.perf_counter() - t0
        rate = nval / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk bytes=%d records=%d values=%d values_per_s=%.0f"
          % (len(blob), nrec, nval, best))
    print("done")


if __name__ == "__main__":
    main()

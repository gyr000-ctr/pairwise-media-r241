
import time

import cases
import core


def main():
    for case in ("tiny", "v1", "v2", "v3", "mixed", "deltas", "numeric"):
        raw, _ev = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.parse(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s bytes=%d frames=%d skipped=%d staging=%d ms=%.3f sum=%.17g "
              "by_ver=%s"
              % (case, len(raw), st["frames"], got["skipped"], st["staging"], dt,
                 got["value_sum"], got["by_ver"]))
    raw, _ev = cases.stream("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.parse(cases.split(raw, "byte"))
        dt = time.perf_counter() - t0
        rate = len(raw) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk bytes=%d bytes_per_s=%.0f" % (len(raw), best))
    print("done")


if __name__ == "__main__":
    main()

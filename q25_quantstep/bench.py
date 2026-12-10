
import time

import cases
import core


def main():
    for case in ("uniform", "bimodal", "heavy", "single", "steps", "sparse",
                 "boundary"):
        ev = cases.events(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.quantiles(ev)
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s events=%d batches=%d weight=%d skipped=%d alloc=%d ms=%.3f "
              "q10=%.17g q50=%.17g q90=%.17g step=%.17g mean=%.17g"
              % (case, len(ev), got["batches"], got["weight"], got["skipped"],
                 st["alloc"], dt, got["q10"], got["q50"], got["q90"],
                 got["step_total"], got["mean"]))
    ev = cases.events("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.quantiles(ev)
        dt = time.perf_counter() - t0
        rate = len(ev) / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk events=%d events_per_s=%.0f" % (len(ev), best))
    print("done")


if __name__ == "__main__":
    main()

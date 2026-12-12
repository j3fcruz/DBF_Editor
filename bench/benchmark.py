"""
Reproducible performance benchmark for the DBF Editor (no invented numbers: it
measures and prints what it measures).

    python bench/benchmark.py                 # 200, 1k, 10k, 50k, 100k records
    python bench/benchmark.py 200 10000       # chosen sizes
    python bench/benchmark.py --json out.json

Each size reports LEGACY (the code paths used before the optimisation) next to
CURRENT (the paths the application uses now), in the same process on the same
fixture, so one run gives a before/after comparison.

Qt-dependent timings (model.data(), proxy sort/filter) run only when PySide6 is
importable; they use the offscreen platform and need no display.
"""
import argparse
import gc
import json
import os
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dbf  # noqa: E402

from core.dbf_engine import DBFEngine  # noqa: E402

SPEC = ("ID N(8,0); NAME C(30); CITY C(20); AMT N(12,2); QTY N(6,0); "
        "DT D; OK L; NOTE M; CODE C(12); REGION C(10)")
SIZES = [200, 1000, 10000, 50000, 100000]


def make_fixture(path: Path, n: int):
    t = dbf.Table(str(path), SPEC, dbf_type="db3", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    for i in range(n):
        t.append({"ID": i, "NAME": f"Customer {i:07d} José", "CITY": f"City {i % 97}",
                  "AMT": Decimal(i % 10000) / 100, "QTY": i % 500,
                  "DT": date(2000 + i % 25, 1 + i % 12, 1 + i % 28), "OK": bool(i % 2),
                  "NOTE": f"note {i}" if i % 10 == 0 else "", "CODE": f"X{i:010d}",
                  "REGION": f"R{i % 13}"})
    for i in range(0, n, 50):           # ~2 % deleted records
        dbf.delete(t[i])
    t.close()


def timed(fn, repeat=1):
    runs = []
    for _ in range(repeat):
        gc.collect()
        t0 = time.perf_counter()
        out = fn()
        runs.append(time.perf_counter() - t0)
    return statistics.median(runs), out


def peak_mem(fn):
    gc.collect()
    tracemalloc.start()
    fn()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return peak / 1e6


def bench_engine(path: Path, n: int) -> dict:
    r = {}
    eng = DBFEngine()
    r["open_s"], _ = timed(lambda: (eng.close(), eng.open(str(path), read_only=True))[1])

    r["metadata_s"], _ = timed(lambda: (eng.get_field_definitions(), eng.get_record_count()))

    def legacy_load():
        recs = eng.get_records(include_deleted=True)
        return recs, [eng.is_deleted(i) for i in range(len(recs))]
    r["load_legacy_s"], _ = timed(legacy_load)
    r["load_legacy_peak_MB"] = peak_mem(legacy_load)

    if hasattr(eng, "get_records_with_deleted"):
        r["load_current_s"], _ = timed(eng.get_records_with_deleted)
        r["load_current_peak_MB"] = peak_mem(eng.get_records_with_deleted)
        a = legacy_load()
        b = eng.get_records_with_deleted()
        r["load_results_identical"] = (a[0] == b[0] and [bool(x) for x in a[1]] == b[1])

    recs = eng.get_records(include_deleted=True)
    names = [f.name for f in eng.get_field_definitions()]
    sample = recs[: min(n, 20000)]
    r["format_legacy_us_per_cell"], _ = timed(
        lambda: [eng.format_value(nm, rec[nm]) for rec in sample for nm in names])
    r["format_legacy_us_per_cell"] = r["format_legacy_us_per_cell"] / (len(sample) * len(names)) * 1e6
    from core.validation import format_value
    specs = [f.to_spec() for f in eng.get_field_definitions()]
    t, _ = timed(lambda: [format_value(sp, rec[sp.name]) for rec in sample for sp in specs])
    r["format_current_us_per_cell"] = t / (len(sample) * len(names)) * 1e6
    eng.close()
    return r


def bench_edit_save(path: Path) -> dict:
    """Single-cell write (including the engine's read-back verification) on a copy."""
    r = {}
    import shutil
    work = path.parent / "edit_copy_dir"
    work.mkdir(exist_ok=True)
    for f in path.parent.glob(path.stem + ".*"):          # .dbf AND its .dbt memo file
        shutil.copy2(f, work / ("edit_copy" + f.suffix))
    copy = work / "edit_copy.dbf"
    eng = DBFEngine()
    if not eng.open(str(copy)):
        r["single_cell_write_ok"] = f"open failed: {eng.last_error}"
        shutil.rmtree(work, ignore_errors=True)
        return r
    r["single_cell_write_s"], res = timed(lambda: eng.update_field(1, "NAME", "Edited José"), repeat=3)
    r["single_cell_write_ok"] = bool(res[0]) or res[1]
    r["save_s"], _ = timed(eng.save)
    eng.close()
    shutil.rmtree(work, ignore_errors=True)
    return r


def bench_qt(path: Path, n: int) -> dict:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from app.table_model import DBFTableModel, DBFFilterProxyModel
    except Exception as e:           # PySide6 not installed here
        return {"qt": f"skipped ({type(e).__name__}: {e})"}
    app = QApplication.instance() or QApplication([])
    r = {}
    eng = DBFEngine()
    eng.open(str(path), read_only=True)
    model = DBFTableModel()
    r["model_set_database_s"], _ = timed(lambda: model.set_database(eng))
    proxy = DBFFilterProxyModel()
    proxy.setSourceModel(model)
    cols = model.columnCount()
    visible = min(60, n)

    def paint_visible():
        for row in range(visible):
            for c in range(cols):
                idx = proxy.index(row, c)
                proxy.data(idx, Qt.DisplayRole)
    r["visible_rows_display_s"], _ = timed(paint_visible, repeat=5)

    r["sort_by_name_s"], _ = timed(lambda: proxy.sort(1, Qt.AscendingOrder))
    r["sort_by_name_again_s"], _ = timed(lambda: proxy.sort(1, Qt.DescendingOrder))
    r["sort_by_recno_s"], _ = timed(lambda: proxy.sort_by_record_number(Qt.AscendingOrder))
    r["filter_all_columns_s"], _ = timed(lambda: proxy.set_search("customer 000012", -1, False))
    proxy.set_search("")
    r["show_deleted_toggle_s"], _ = timed(lambda: proxy.set_show_deleted(True))
    model.set_database(None)
    eng.close()
    return r


def rss_mb():
    try:
        import psutil
        return psutil.Process().memory_info().rss / 1e6
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sizes", nargs="*", type=int, default=SIZES)
    ap.add_argument("--json")
    args = ap.parse_args()
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        for n in args.sizes:
            path = Path(tmp) / f"bench_{n}.dbf"
            t0 = time.perf_counter()
            make_fixture(path, n)
            print(f"\n=== {n:,} records  (fixture {path.stat().st_size / 1e6:.1f} MB, "
                  f"built in {time.perf_counter() - t0:.1f}s) ===")
            res = {}
            res.update(bench_engine(path, n))
            res.update(bench_edit_save(path))
            res.update(bench_qt(path, n))
            res["process_rss_MB"] = rss_mb()
            results[n] = res
            for k, v in res.items():
                print(f"  {k:32s} {v:.5f}" if isinstance(v, float) else f"  {k:32s} {v}")
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
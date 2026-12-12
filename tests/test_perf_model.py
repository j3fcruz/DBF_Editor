"""Performance-related behaviour: single-pass load equals the legacy two-pass
load, cached FieldSpec formatting equals engine.format_value, and the sort-key
cache never serves stale keys after an edit / append / undo."""
import dbf
import pytest
from PySide6.QtCore import Qt

from app.table_model import DBFTableModel, DBFFilterProxyModel, SORT_ROLE
from core.dbf_engine import DBFEngine
from tests.conftest import make_table


@pytest.fixture
def engine(legacy_dbf):
    e = DBFEngine()
    assert e.open(str(legacy_dbf), read_only=True)
    yield e
    e.close()


def test_single_pass_load_matches_legacy(engine):
    legacy_rows = engine.get_records(include_deleted=True)
    legacy_flags = [engine.is_deleted(i) for i in range(len(legacy_rows))]
    rows, flags = engine.get_records_with_deleted()
    assert rows == legacy_rows
    assert flags == [bool(f) for f in legacy_flags]


def test_single_pass_load_keeps_deleted_records(tmp_path):
    p = make_table(tmp_path / "d.dbf")
    t = dbf.Table(str(p)); t.open(dbf.READ_WRITE)
    dbf.delete(t[1]); t.close()
    e = DBFEngine(); assert e.open(str(p), read_only=True)
    rows, flags = e.get_records_with_deleted()
    e.close()
    assert len(rows) == 3 and flags == [False, True, False]


def test_empty_table_loads(tmp_path):
    p = tmp_path / "empty.dbf"
    t = dbf.Table(str(p), "NAME C(10)", codepage="cp1252"); t.open(dbf.READ_WRITE); t.close()
    e = DBFEngine(); assert e.open(str(p), read_only=True)
    assert e.get_records_with_deleted() == ([], [])
    m = DBFTableModel(); m.set_database(e)
    assert m.rowCount() == 0 and m.columnCount() == 1
    e.close()


def test_cached_spec_display_equals_engine_format(engine):
    m = DBFTableModel(); m.set_database(engine)
    for r in range(m.rowCount()):
        for c, name in enumerate(m.field_names):
            assert m.display_text(r, c) == engine.format_value(name, m.get_cell_data(r, c))


def test_non_ascii_survives(engine):
    m = DBFTableModel(); m.set_database(engine)
    assert m.display_text(2, 0) == "Chloé"


def test_sort_key_cache_matches_uncached(engine):
    m = DBFTableModel(); m.set_database(engine)
    for c in range(m.columnCount()):
        for r in range(m.rowCount()):
            expected = DBFTableModel._sort_key(m.get_cell_data(r, c))
            assert m.sort_key_at(r, c) == expected
            assert m.sort_key_at(r, c) == expected        # second hit comes from cache
            assert m.data(m.index(r, c), SORT_ROLE) == expected


def test_sort_cache_invalidated_by_apply_append_remove_refresh(engine):
    m = DBFTableModel(); m.set_database(engine)
    before = m.sort_key_at(0, 0)
    m.apply_values(0, {"NAME": "Zed"})
    assert m.sort_key_at(0, 0) != before and m.sort_key_at(0, 0) == (4, "zed")

    n = m.append_row({"NAME": "Appended"})
    assert m.sort_key_at(n, 0) == (4, "appended")
    m.remove_last_row()
    m.append_row({"NAME": "Other"})                      # same row index, different value
    assert m.sort_key_at(n, 0) == (4, "other")

    m.refresh_record(0)                                   # re-read from the engine
    assert m.sort_key_at(0, 0) == (4, "alice")


def test_sort_cache_cleared_on_reload_and_close(engine):
    m = DBFTableModel(); m.set_database(engine)
    m.sort_key_at(0, 0)
    assert m._sort_cache
    m.set_database(None)
    assert not m._sort_cache and m._specs == []


def test_proxy_sorting_uses_current_values(engine):
    m = DBFTableModel(); m.set_database(engine)
    p = DBFFilterProxyModel(); p.setSourceModel(m)
    p.sort(0, Qt.AscendingOrder)
    assert [p.data(p.index(i, 0)) for i in range(3)] == ["Alice", "Bob", "Chloé"]
    m.apply_values(0, {"NAME": "Zed"})
    p.sort(0, Qt.AscendingOrder)
    assert [p.data(p.index(i, 0)) for i in range(3)] == ["Bob", "Chloé", "Zed"]
    # visible numbering stays sequential whatever the order
    assert [p.headerData(i, Qt.Vertical, Qt.DisplayRole) for i in range(3)] == ["1", "2", "3"]


def test_sort_key_lists_stay_in_step_with_edits(engine):
    m = DBFTableModel(); m.set_database(engine)
    m.sort_key_at(0, 0)                                   # builds column 0
    assert len(m._sort_cache[0]) == m.rowCount()
    m.apply_values(1, {"NAME": "Bob2"})
    assert m._sort_cache[0][1] == (4, "bob2")             # one row refreshed, list kept
    n = m.append_row({"NAME": "New"})
    assert len(m._sort_cache[0]) == m.rowCount() and m.sort_key_at(n, 0) == (4, "new")
    m.remove_last_row()
    assert len(m._sort_cache[0]) == m.rowCount()


def test_record_order_ascending_needs_no_comparisons(engine):
    calls = []

    class Counting(DBFFilterProxyModel):
        def lessThan(self, left, right):
            calls.append(1)
            return super().lessThan(left, right)

    m = DBFTableModel(); m.set_database(engine)
    p = Counting(); p.setSourceModel(m)
    p.sort(0, Qt.AscendingOrder)                          # column sort: comparisons expected
    assert calls
    calls.clear()
    p.sort_by_record_number(Qt.AscendingOrder)
    assert not calls and p.sort_by_recno
    assert [p.recno_for_proxy_row(r) for r in range(p.rowCount())] == [0, 1, 2]
    p.set_show_deleted(True); p.set_search("a"); p.set_search("")
    assert not calls                                      # filtering never re-sorts either


def test_record_order_descending_and_new_rows(engine):
    m = DBFTableModel(); m.set_database(engine)
    p = DBFFilterProxyModel(); p.setSourceModel(m)
    p.sort_by_record_number(Qt.DescendingOrder)
    assert [p.recno_for_proxy_row(r) for r in range(p.rowCount())] == [2, 1, 0]
    p.sort_by_record_number(Qt.AscendingOrder)
    n = m.append_row({"NAME": "Zed"})
    assert [p.recno_for_proxy_row(r) for r in range(p.rowCount())] == [0, 1, 2, n]
    m.remove_last_row()
    assert [p.recno_for_proxy_row(r) for r in range(p.rowCount())] == [0, 1, 2]
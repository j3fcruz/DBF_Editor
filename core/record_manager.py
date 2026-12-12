"""
Record Manager - record-level operations on top of DBFEngine.

All methods take physical DBF record numbers (0-based), not GUI row numbers.
"""
import logging
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)


class RecordManager:
    """Manages record-level operations"""

    def __init__(self, dbf_engine):
        self.dbf_engine = dbf_engine

    def add_record(self, data: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
        return self.dbf_engine.append_record(data or {})

    def edit_field(self, recno: int, field_name: str, value: Any) -> Tuple[bool, str]:
        return self.dbf_engine.update_field(recno, field_name, value)

    def edit_record(self, recno: int, data: Dict[str, Any]) -> Tuple[bool, str]:
        return self.dbf_engine.update_record_fields(recno, data)

    def delete_record(self, recno: int) -> Tuple[bool, str]:
        if self.dbf_engine.delete_record(recno):
            return True, f"Record {recno + 1} marked deleted"
        return False, f"Failed to delete record {recno + 1}: {self.dbf_engine.last_error}"

    def delete_records(self, recnos: List[int]) -> Tuple[bool, str]:
        failed = [r for r in recnos if not self.dbf_engine.delete_record(r)]
        if failed:
            return False, (f"{len(recnos) - len(failed)} deleted, {len(failed)} failed "
                           f"(records {[r + 1 for r in failed]}): {self.dbf_engine.last_error}")
        return True, f"{len(recnos)} record(s) marked deleted"

    def undelete_record(self, recno: int) -> Tuple[bool, str]:
        if self.dbf_engine.undelete_record(recno):
            return True, f"Record {recno + 1} restored"
        return False, f"Failed to restore record {recno + 1}: {self.dbf_engine.last_error}"

    def duplicate_record(self, recno: int) -> Tuple[bool, str]:
        if self.dbf_engine.duplicate_record(recno):
            return True, f"Record {recno + 1} duplicated"
        return False, f"Failed to duplicate record {recno + 1}: {self.dbf_engine.last_error}"

    def get_records(self) -> List[Dict[str, Any]]:
        return self.dbf_engine.get_records()

    def search_records(self, query: str, field_name: Optional[str] = None,
                       exact: bool = False) -> List[int]:
        """Return record numbers whose formatted value matches (case-insensitive)."""
        q = query.strip().lower()
        matches = []
        for recno, record in enumerate(self.get_records()):
            items = ([(field_name, record.get(self.dbf_engine.resolve_field_name(field_name)))]
                     if field_name else list(record.items()))
            for name, value in items:
                text = self.dbf_engine.format_value(name, value).lower()
                if (text == q) if exact else (q in text):
                    matches.append(recno)
                    break
        return matches

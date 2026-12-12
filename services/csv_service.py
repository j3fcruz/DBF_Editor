"""
CSV Service - import CSV into a new DBF, export DBF to CSV.
"""
import csv
import logging
from pathlib import Path
from typing import Tuple, List, Any, Optional

from core.dbf_engine import DBFEngine, DEFAULT_CODEPAGE
from services.import_schema import ImportPlan, ImportResult, build_plan, write_plan

logger = logging.getLogger(__name__)


class CSVService:
    """Service for CSV import/export operations"""

    @staticmethod
    def read_csv(csv_path: str, encoding: str = 'utf-8-sig',
                 delimiter: Optional[str] = None) -> Tuple[List[str], List[List[str]], str]:
        """Return (headers, rows, delimiter used). Raises UnicodeDecodeError /
        csv.Error / ValueError with a clear message on bad input."""
        path = Path(csv_path)
        with open(path, 'r', encoding=encoding, newline='') as fh:
            text = fh.read()
        if not text.strip():
            raise ValueError("The CSV file is empty")
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(text[:65536], delimiters=',;\t|').delimiter
            except csv.Error:
                delimiter = ','
        reader = csv.reader(text.splitlines(), delimiter=delimiter)
        all_rows = [row for row in reader]
        # Drop fully blank lines only (they carry no data)
        all_rows = [r for r in all_rows if any(c.strip() for c in r)]
        if not all_rows:
            raise ValueError("The CSV file has no rows")
        headers, rows = all_rows[0], all_rows[1:]
        return headers, rows, delimiter

    @staticmethod
    def plan_import(csv_path: str, encoding: str = 'utf-8-sig', delimiter: Optional[str] = None,
                    codepage: str = DEFAULT_CODEPAGE) -> ImportPlan:
        headers, rows, _ = CSVService.read_csv(csv_path, encoding, delimiter)
        return build_plan(headers, rows, codepage)

    @staticmethod
    def import_from_csv(csv_path: str, encoding: str = 'utf-8-sig', sample_rows: int = -1):
        """Backwards-compatible: return (rows as dicts keyed by DBF field name, fields)."""
        plan = CSVService.plan_import(csv_path, encoding)
        rows = plan.rows if sample_rows <= 0 else plan.rows[:sample_rows]
        names = [f.name for f in plan.fields]
        return [dict(zip(names, r)) for r in rows], plan.fields

    @staticmethod
    def create_dbf_from_csv(csv_path: str, output_dbf_path: str, encoding: str = 'utf-8-sig',
                            codepage: str = DEFAULT_CODEPAGE,
                            plan: Optional[ImportPlan] = None) -> Tuple[bool, str]:
        result = CSVService.create_dbf_from_csv_detailed(csv_path, output_dbf_path, encoding,
                                                         codepage, plan)
        msg = result.message
        if result.errors:
            msg += "\n\n" + "\n".join(result.errors[:20])
        return result.ok, msg

    @staticmethod
    def create_dbf_from_csv_detailed(csv_path: str, output_dbf_path: str,
                                     encoding: str = 'utf-8-sig',
                                     codepage: str = DEFAULT_CODEPAGE,
                                     plan: Optional[ImportPlan] = None) -> ImportResult:
        try:
            if plan is None:
                plan = CSVService.plan_import(csv_path, encoding, codepage=codepage)
        except UnicodeDecodeError as e:
            return ImportResult(False, f"The file is not valid {encoding} text ({e.reason} at byte "
                                       f"{e.start}). Choose the correct encoding.")
        except (ValueError, csv.Error, OSError) as e:
            return ImportResult(False, f"Could not read CSV: {e}")
        return write_plan(plan, output_dbf_path, codepage)

    @staticmethod
    def export_to_csv(dbf_engine: DBFEngine, output_path: str, encoding: str = 'utf-8',
                      include_deleted: bool = False) -> Tuple[bool, str]:
        try:
            if dbf_engine.table is None:
                return False, "No database loaded"
            fields = dbf_engine.get_field_definitions()
            names = [f.name for f in fields]
            count = 0
            with open(output_path, 'w', newline='', encoding=encoding) as fh:
                writer = csv.writer(fh)
                writer.writerow(names)
                for recno, record in enumerate(dbf_engine.get_records()):
                    if not include_deleted and dbf_engine.is_deleted(recno):
                        continue
                    writer.writerow([dbf_engine.format_value(n, record[n]) for n in names])
                    count += 1
            logger.info(f"Exported {count} records to CSV: {output_path}")
            return True, f"Exported {count} records to {Path(output_path).name}"
        except UnicodeEncodeError as e:
            return False, f"Some text cannot be written as {encoding}: {e}"
        except OSError as e:
            logger.error(f"Error exporting CSV: {e}")
            return False, f"Export error: {e}"

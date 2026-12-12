"""
Excel Service - import XLSX into a new DBF, export DBF to XLSX.
"""
import logging
from pathlib import Path
from typing import Tuple, List, Any, Optional

from openpyxl import Workbook, load_workbook

from core.dbf_engine import DBFEngine, DEFAULT_CODEPAGE
from core.validation import UnreadableValue
from services.import_schema import ImportPlan, ImportResult, build_plan, write_plan

logger = logging.getLogger(__name__)


class ExcelService:
    """Service for Excel import/export operations"""

    @staticmethod
    def read_excel(excel_path: str, sheet: Any = 0) -> Tuple[List[Any], List[List[Any]]]:
        wb = load_workbook(excel_path, read_only=True, data_only=True)
        try:
            ws = wb.worksheets[sheet] if isinstance(sheet, int) else wb[sheet]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
        rows = [r for r in rows if any(c is not None and str(c).strip() != '' for c in r)]
        if not rows:
            raise ValueError("The worksheet is empty")
        headers = rows[0]
        # Trim trailing empty header columns that contain no data
        while headers and (headers[-1] is None or str(headers[-1]).strip() == '') and \
                all(len(r) < len(headers) or r[len(headers) - 1] in (None, '') for r in rows[1:]):
            headers = headers[:-1]
        return list(headers), [list(r) for r in rows[1:]]

    @staticmethod
    def plan_import(excel_path: str, sheet: Any = 0,
                    codepage: str = DEFAULT_CODEPAGE) -> ImportPlan:
        headers, rows = ExcelService.read_excel(excel_path, sheet)
        return build_plan(headers, rows, codepage)

    @staticmethod
    def import_from_excel(excel_path: str, sheet_name: Any = 0, sample_rows: int = -1):
        """Backwards-compatible: return (rows as dicts, fields)."""
        plan = ExcelService.plan_import(excel_path, sheet_name)
        rows = plan.rows if sample_rows <= 0 else plan.rows[:sample_rows]
        names = [f.name for f in plan.fields]
        return [dict(zip(names, r)) for r in rows], plan.fields

    @staticmethod
    def create_dbf_from_excel(excel_path: str, output_dbf_path: str, sheet_name: Any = 0,
                              codepage: str = DEFAULT_CODEPAGE,
                              plan: Optional[ImportPlan] = None) -> Tuple[bool, str]:
        try:
            if plan is None:
                plan = ExcelService.plan_import(excel_path, sheet_name, codepage)
        except Exception as e:
            return False, f"Could not read Excel file: {e}"
        result: ImportResult = write_plan(plan, output_dbf_path, codepage)
        msg = result.message
        if result.errors:
            msg += "\n\n" + "\n".join(result.errors[:20])
        return result.ok, msg

    @staticmethod
    def export_to_excel(dbf_engine: DBFEngine, output_path: str,
                        include_deleted: bool = False) -> Tuple[bool, str]:
        try:
            if dbf_engine.table is None:
                return False, "No database loaded"
            fields = dbf_engine.get_field_definitions()
            names = [f.name for f in fields]
            wb = Workbook()
            ws = wb.active
            ws.title = "Data"
            ws.append(names)
            count = 0
            for recno, record in enumerate(dbf_engine.get_records()):
                if not include_deleted and dbf_engine.is_deleted(recno):
                    continue
                ws.append([str(v) if isinstance(v, UnreadableValue) else record[n]
                           for n, v in ((n, record[n]) for n in names)])
                # openpyxl turns any text starting with '=' into a formula. DBF text is
                # data, never a formula: force string cells (also blocks formula injection).
                for cell in ws[ws.max_row]:
                    if isinstance(cell.value, str):
                        cell.data_type = 's'
                count += 1
            for col_idx, f in enumerate(fields, 1):
                ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = \
                    max(len(f.name), min(f.width, 40), 10)
            wb.save(output_path)
            logger.info(f"Exported {count} records to Excel: {output_path}")
            return True, f"Exported {count} records to {Path(output_path).name}"
        except Exception as e:
            logger.error(f"Error exporting Excel: {e}")
            return False, f"Export error: {e}"

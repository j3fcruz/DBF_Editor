"""
Schema Manager - Operations for managing DBF schema (fields)
"""
import logging
from typing import List, Dict, Any, Tuple, Optional
from core.dbf_engine import DBFField

logger = logging.getLogger(__name__)


class SchemaManager:
    """Manages schema-level operations"""

    def __init__(self, dbf_engine):
        self.dbf_engine = dbf_engine

    def get_fields(self) -> List[DBFField]:
        """Get all field definitions"""
        return self.dbf_engine.get_field_definitions()

    def get_field_info(self, field_name: str) -> Optional[Dict[str, Any]]:
        """Get information about a specific field"""
        fields = self.get_fields()
        for field in fields:
            if field.name == field_name:
                return field.to_dict()
        return None

    def add_field(self, field: DBFField) -> Tuple[bool, str]:
        """Add a new field to the schema"""
        try:
            if self.dbf_engine.table is None:
                return False, "No database loaded"

            # Check if field already exists
            existing_fields = self.get_fields()
            if any(f.name == field.name for f in existing_fields):
                return False, f"Field '{field.name}' already exists"

            # This requires schema migration in the actual implementation
            # For now, we'll log it as a limitation
            logger.warning("Field addition requires safe schema migration")
            return False, "Schema modification requires safe migration (use Migration Engine)"

        except Exception as e:
            logger.error(f"Error adding field: {e}")
            return False, f"Error: {e}"

    def rename_field(self, old_name: str, new_name: str) -> Tuple[bool, str]:
        """Rename a field"""
        try:
            if self.dbf_engine.table is None:
                return False, "No database loaded"

            # Check if old field exists
            fields = self.get_fields()
            if not any(f.name == old_name for f in fields):
                return False, f"Field '{old_name}' not found"

            # Check if new name already exists
            if any(f.name == new_name for f in fields):
                return False, f"Field '{new_name}' already exists"

            logger.warning("Field renaming requires safe schema migration")
            return False, "Schema modification requires safe migration (use Migration Engine)"

        except Exception as e:
            logger.error(f"Error renaming field: {e}")
            return False, f"Error: {e}"

    def modify_field(self, field_name: str, new_width: int = None, new_decimals: int = None) -> Tuple[bool, str]:
        """Modify field properties"""
        try:
            if self.dbf_engine.table is None:
                return False, "No database loaded"

            fields = self.get_fields()
            field = None
            for f in fields:
                if f.name == field_name:
                    field = f
                    break

            if not field:
                return False, f"Field '{field_name}' not found"

            logger.warning("Field modification requires safe schema migration")
            return False, "Schema modification requires safe migration (use Migration Engine)"

        except Exception as e:
            logger.error(f"Error modifying field: {e}")
            return False, f"Error: {e}"

    def delete_field(self, field_name: str) -> Tuple[bool, str]:
        """Delete a field from the schema"""
        try:
            if self.dbf_engine.table is None:
                return False, "No database loaded"

            fields = self.get_fields()
            if not any(f.name == field_name for f in fields):
                return False, f"Field '{field_name}' not found"

            if len(fields) == 1:
                return False, "Cannot delete the last field"

            logger.warning("Field deletion requires safe schema migration")
            return False, "Schema modification requires safe migration (use Migration Engine)"

        except Exception as e:
            logger.error(f"Error deleting field: {e}")
            return False, f"Error: {e}"

    def validate_schema(self) -> Tuple[bool, List[str]]:
        """Validate the current schema"""
        try:
            warnings = []
            fields = self.get_fields()

            if not fields:
                return False, ["No fields defined"]

            # Check for duplicate field names
            field_names = [f.name for f in fields]
            if len(field_names) != len(set(field_names)):
                warnings.append("Duplicate field names detected")

            # Check for field name issues
            for field in fields:
                if len(field.name) > 10:
                    warnings.append(f"Field '{field.name}' exceeds 10 character limit")

                if not field.name.replace('_', '').isalnum():
                    warnings.append(f"Field '{field.name}' contains invalid characters")

                # Check field type
                if field.field_type not in DBFField.FIELD_TYPES:
                    warnings.append(f"Field '{field.name}' has unsupported type: {field.field_type}")

            return len(warnings) == 0, warnings

        except Exception as e:
            logger.error(f"Error validating schema: {e}")
            return False, [f"Validation error: {e}"]

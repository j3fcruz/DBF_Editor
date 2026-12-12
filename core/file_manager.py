"""
File Manager - File operations and validation
"""
import logging
import os
from pathlib import Path
from typing import List, Tuple, Optional
import json

logger = logging.getLogger(__name__)


class FileManager:
    """Manages file operations and recent files"""

    def __init__(self):
        self.recent_files_path = Path.home() / '.patronhubdevs' / 'recent_files.json'
        self.recent_files_path.parent.mkdir(parents=True, exist_ok=True)
        self.recent_files = self._load_recent_files()
        self.max_recent = 10

    def save_recent_file(self, file_path: str) -> None:
        """Add a file to recent files list"""
        try:
            path = Path(file_path)
            if not path.exists():
                return

            path_str = str(path.absolute())

            # Remove if already exists
            self.recent_files = [f for f in self.recent_files if f['path'] != path_str]

            # Add to beginning
            self.recent_files.insert(0, {
                'path': path_str,
                'name': path.name,
                'timestamp': str(Path.stat(path).st_mtime)
            })

            # Keep only max_recent
            self.recent_files = self.recent_files[:self.max_recent]

            self._save_recent_files()

        except Exception as e:
            logger.error(f"Error saving recent file: {e}")

    def get_recent_files(self) -> List[dict]:
        """Get list of recent files"""
        # Filter out files that no longer exist
        valid_recent = []
        for file_info in self.recent_files:
            try:
                if Path(file_info['path']).is_file():
                    valid_recent.append(file_info)
            except (OSError, ValueError):
                continue

        return valid_recent

    def clear_recent_files(self) -> None:
        """Clear all recent files"""
        self.recent_files = []
        self._save_recent_files()

    def remove_recent_file(self, file_path: str) -> None:
        """Remove a file from recent files"""
        path_str = str(Path(file_path).absolute())
        self.recent_files = [f for f in self.recent_files if f['path'] != path_str]
        self._save_recent_files()

    def _load_recent_files(self) -> List[dict]:
        """Load recent files from storage"""
        try:
            if self.recent_files_path.exists():
                with open(self.recent_files_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                # Only accept the expected shape; ignore anything else
                if isinstance(data, list):
                    return [d for d in data if isinstance(d, dict)
                            and isinstance(d.get('path'), str) and isinstance(d.get('name'), str)][:50]
        except Exception as e:
            logger.warning(f"Error loading recent files: {e}")

        return []

    def _save_recent_files(self) -> None:
        """Save recent files to storage"""
        try:
            tmp = self.recent_files_path.with_suffix('.json.tmp')
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self.recent_files, f, indent=2)
            os.replace(tmp, self.recent_files_path)
        except Exception as e:
            logger.error(f"Error saving recent files: {e}")

    @staticmethod
    def validate_dbf_file(file_path: str) -> Tuple[bool, str]:
        """Validate that a file is a valid DBF file"""
        try:
            path = Path(file_path)

            if not path.exists():
                return False, "File not found"

            if path.suffix.lower() != '.dbf':
                return False, "File is not a .dbf file"

            # Check file size (DBF header is at least 32 bytes)
            if path.stat().st_size < 32:
                return False, "File is too small to be a valid DBF file"

            # Read first byte to check DBF version marker
            with open(path, 'rb') as f:
                first_byte = f.read(1)[0]

                # Valid DBF version markers
                valid_markers = [0x03, 0x83, 0x02, 0x82, 0x04, 0x84, 0xF5, 0xE5]
                if first_byte not in valid_markers:
                    return False, f"Invalid DBF version marker: 0x{first_byte:02X}"

            return True, "Valid DBF file"

        except Exception as e:
            return False, f"Validation error: {e}"

    @staticmethod
    def get_file_info(file_path: str) -> dict:
        """Get file information"""
        try:
            path = Path(file_path)

            if not path.exists():
                return {}

            stat = path.stat()
            return {
                'path': str(path.absolute()),
                'name': path.name,
                'size': stat.st_size,
                'size_readable': FileManager._format_size(stat.st_size),
                'created': stat.st_ctime,
                'modified': stat.st_mtime,
                'is_readable': path.is_file() and os.access(str(path), os.R_OK),
                'is_writable': path.is_file() and os.access(str(path), os.W_OK),
            }

        except Exception as e:
            logger.error(f"Error getting file info: {e}")
            return {}

    @staticmethod
    def _format_size(bytes_size: int) -> str:
        """Format bytes to human-readable size"""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if bytes_size < 1024.0:
                return f"{bytes_size:.2f} {unit}"
            bytes_size /= 1024.0

        return f"{bytes_size:.2f} TB"

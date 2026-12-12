"""
Encoding Manager - Detect and manage character encodings
"""
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)


class EncodingManager:
    """Manages character encoding detection and conversion"""

    # Common DBF encodings
    COMMON_ENCODINGS = {
        'cp437': 'DOS (US)',
        'cp850': 'DOS (Multi-lingual)',
        'cp865': 'DOS (Nordic)',
        'cp1252': 'Windows Western',
        'iso8859_1': 'ISO 8859-1 (Western)',
        'iso8859_2': 'ISO 8859-2 (Central/Eastern European)',
        'utf-8': 'UTF-8',
        'big5': 'Traditional Chinese',
        'gb2312': 'Simplified Chinese',
        'shift_jis': 'Japanese',
        'euc-kr': 'Korean',
    }

    DBF_CODEPAGE_MAP = {
        0x01: 'cp437',
        0x02: 'cp850',
        0x03: 'cp1252',
        0x04: 'cp437',  # Mac Cyrillic
        0x08: 'cp865',
        0x09: 'cp437',
        0x0A: 'cp437',
        0x14: 'cp437',  # Chinese
        0xC8: 'cp1250',  # Eastern European
        0xC9: 'cp1251',  # Cyrillic
        0xCA: 'cp1252',  # Western
        0xCB: 'cp1253',  # Greek
        0xCC: 'cp1254',  # Turkish
    }

    @staticmethod
    def detect_encoding(file_path: str) -> Tuple[str, float]:
        """
        Detect encoding of a file using chardet

        Returns: (encoding, confidence)
        """
        try:
            try:
                import chardet          # optional; not a runtime requirement
            except ImportError:
                return 'cp1252', 0.0
            with open(file_path, 'rb') as f:
                raw_data = f.read(100000)  # Read first 100KB

            detected = chardet.detect(raw_data)
            encoding = detected.get('encoding', 'cp1252') or 'cp1252'
            confidence = detected.get('confidence', 0.0)

            logger.info(f"Detected encoding: {encoding} (confidence: {confidence:.2%})")
            return encoding, confidence

        except Exception as e:
            logger.warning(f"Error detecting encoding: {e}")
            return 'cp1252', 0.0  # Default to Windows Western

    @staticmethod
    def get_encoding_name(encoding: str) -> str:
        """Get human-readable name for encoding"""
        return EncodingManager.COMMON_ENCODINGS.get(encoding, encoding)

    @staticmethod
    def dbf_codepage_to_encoding(codepage: int) -> str:
        """Convert DBF codepage byte to Python encoding"""
        return EncodingManager.DBF_CODEPAGE_MAP.get(codepage, 'cp1252')

    @staticmethod
    def list_common_encodings() -> dict:
        """Get list of common encodings"""
        return EncodingManager.COMMON_ENCODINGS.copy()

    @staticmethod
    def try_decode(data: bytes, encoding: str) -> Tuple[bool, str]:
        """Try to decode bytes with specified encoding"""
        try:
            decoded = data.decode(encoding)
            return True, decoded
        except (UnicodeDecodeError, LookupError) as e:
            return False, str(e)

    @staticmethod
    def convert_text(text: str, from_encoding: str, to_encoding: str) -> str:
        """Convert text from one encoding to another"""
        try:
            # Encode to bytes using source encoding
            bytes_data = text.encode(from_encoding)
            # Decode using target encoding
            converted = bytes_data.decode(to_encoding)
            return converted
        except Exception as e:
            logger.warning(f"Error converting encoding: {e}")
            return text

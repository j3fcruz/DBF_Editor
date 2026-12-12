"""
Logging Service - Application logging configuration
"""
import logging
import logging.handlers
from pathlib import Path
from datetime import datetime


class LoggingService:
    """Configures and manages application logging"""

    _initialized = False

    @staticmethod
    def setup_logging(app_name: str = "PatronHubDevs-DBF-Editor",
                     log_level: int = logging.INFO) -> None:
        """Setup application logging"""

        if LoggingService._initialized:
            return

        # Create logs directory
        log_dir = Path.home() / '.patronhubdevs' / 'logs'
        log_dir.mkdir(parents=True, exist_ok=True)

        # Create logger
        logger = logging.getLogger()
        logger.setLevel(log_level)

        # Create formatters
        file_formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )

        console_formatter = logging.Formatter(
            '%(levelname)s: %(message)s'
        )

        # File handler (rotating)
        log_file = log_dir / f"{datetime.now().strftime('%Y%m%d')}.log"
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=10*1024*1024,  # 10 MB
            backupCount=5
        )
        file_handler.setLevel(log_level)
        file_handler.setFormatter(file_formatter)

        # Console handler
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.WARNING)
        console_handler.setFormatter(console_formatter)

        # Add handlers
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

        # Log startup
        logger.info(f"{app_name} logging initialized")

        LoggingService._initialized = True

    @staticmethod
    def get_logger(name: str) -> logging.Logger:
        """Get a logger for a module"""
        return logging.getLogger(name)

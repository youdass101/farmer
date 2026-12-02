"""Compatibility entry point for the tray regression checks."""
from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).with_name("test_tray_writes.py")), run_name="__main__")

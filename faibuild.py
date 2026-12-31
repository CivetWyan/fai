"""Expose faiBuild modules under their original lowercase import on case-sensitive disks."""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().with_name("faiBuild"))]

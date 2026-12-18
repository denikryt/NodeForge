"""Verify the ordinary CPython test environment independently of pytest state."""

from pathlib import Path
import subprocess
import sys


def test_environment_does_not_preload_bpy():
    """NodeForge must import in a fresh CPython process without Blender."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, sys\n"
            "assert 'bpy' not in sys.modules, 'bpy was preloaded'\n"
            "assert importlib.util.find_spec('bpy') is None, 'bpy is importable'\n"
            "import NodeForge\n"
            "assert 'bpy' not in sys.modules, 'NodeForge imported bpy'\n",
        ],
        cwd=Path(__file__).resolve().parents[3],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

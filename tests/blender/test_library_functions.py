from helpers import *

import json
import tempfile
from pathlib import Path

from NodeForge.environment import packages




def _write_package_manifest(root: Path, package_id: str, *, contents=None, python=False):
    payload = {
        "schema_version": 1,
        "id": package_id,
        "name": package_id,
        "version": "1.0.0",
        "author": "Tests",
        "description": "Blender package regression fixture.",
        "nodeforge_min_version": "0.49.47",
        "nodeforge_max_version": None,
        "contents": contents or {"functions": "functions"},
        "permissions": {"python": bool(python)},
    }
    (root / "nodeforge_package.json").write_text(json.dumps(payload), encoding="utf-8")


def test_group_display_name_failure_preserves_each_fallback(caplog):
    """An unreadable module name keeps local, library and generated-name titles usable."""
    import logging
    from types import SimpleNamespace
    from NodeForge.blender import library_groups

    error = RuntimeError('module display sentinel')
    for metadata, expected in (({'nodeforge_local_function_name': 'local_cube'}, 'Local Cube'),
                               ({'nodeforge_library_name': 'library_cube'}, 'LibraryCube'),
                               ({}, 'SampleCube')):
        def get(key):
            """Fail only the preferred title, preserving the remaining lookup order."""
            if key == 'nodeforge_module_name':
                raise error
            return metadata.get(key)

        group = SimpleNamespace(name='NodeForge.fn.sample_cube', get=get)
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=library_groups.__name__):
            assert library_groups.display_name_for_group(group) == expected
        record, = caplog.records
        assert record.levelno == logging.DEBUG
        assert 'nodeforge_module_name' in record.getMessage() and 'function-group display' in record.getMessage()
        assert record.exc_info[1] is error

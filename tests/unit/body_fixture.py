"""Shared low-level semantic-body fixture using real terminal return contracts."""

import ast

from NodeForge.semantic.body import lower_basic_body
from NodeForge.semantic.source_callables import analyze_local_return_shape


def lower_test_body(statements, **kwargs):
    """Pass the ordinary function return shape when a fixture ends in return."""
    if statements and isinstance(statements[-1], ast.Return):
        fn = ast.FunctionDef(name="fixture", args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
                            kw_defaults=[], defaults=[]), body=list(statements), decorator_list=[])
        kwargs["terminal_return_shape"] = analyze_local_return_shape(fn)
    kwargs["allow_root_input"] = True
    return lower_basic_body(statements, **kwargs)

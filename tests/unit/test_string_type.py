"""Unit coverage for the public runtime String semantic type."""

import ast

from NodeForge.semantic.constants import TYPE_STRING, TYPE_TOKEN_NAMES
from NodeForge.blender import raw_nodes


def test_string_type_token_and_raw_node_support():
    assert TYPE_TOKEN_NAMES["String"] == TYPE_STRING
    assert TYPE_STRING in raw_nodes._SUPPORTED_TYPES


def test_raw_node_string_type_is_owned_by_type_token_vocabulary():
    expr = ast.parse('node("FunctionNodeInputString", output="String", typ=String)', mode="eval").body
    assert isinstance(expr.keywords[-1].value, ast.Name)
    assert TYPE_TOKEN_NAMES[expr.keywords[-1].value.id] is TYPE_STRING

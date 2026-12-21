"""Public declarations and invocation types for dynamic extension results."""

from .core.extension_result_api import DynamicResults, ResultRuntimeArg, ResultStaticArg
from .core.nf_types import NFType
from .core.result_keys import validate_named_result_key

__all__ = ["DynamicResults", "ResultRuntimeArg", "ResultStaticArg", "validate_named_result_key", "NFType"]

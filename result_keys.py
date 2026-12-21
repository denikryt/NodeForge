"""Public exact named-result key validation API."""

from .core.result_keys import is_exact_attribute_key, validate_named_result_key

__all__ = ["is_exact_attribute_key", "validate_named_result_key"]

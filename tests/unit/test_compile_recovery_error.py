"""Structured errors preserve exception identity, not only string descriptions."""

from NodeForge.core.errors import CompileRecoveryError, CompileError, InternalCompilerError, NFError
from NodeForge.environment.packages import PackageError


def test_recovery_error_preserves_primary_and_all_cleanup_failures():
    """A cleanup failure cannot be mistaken for normal semantic cancellation."""
    primary = CompileError("primary")
    cleanup = [RuntimeError("first cleanup"), ValueError("second cleanup")]
    error = CompileRecoveryError(primary, cleanup, phase="discard")
    assert error.primary_error is primary
    assert error.cleanup_errors == tuple(cleanup)
    assert error.may_have_mutated
    assert all(str(item) in str(error) for item in [primary, *cleanup])


def test_partial_progress_preserves_logical_names():
    """Publication errors report even uncertain attempted replacements."""
    primary = RuntimeError("remap failed")
    error = CompileRecoveryError(primary, phase="remap", completed=["Leaf"], pending=["Root"])
    assert error.primary_error is primary
    assert error.completed == ("Leaf",)
    assert error.pending == ("Root",)
    assert error.cleanup_errors == ()



def test_compiler_error_hierarchy_preserves_existing_catch_contract():
    """Internal and package errors remain compatible with existing compiler catches."""
    assert issubclass(NFError, Exception)
    assert issubclass(CompileError, NFError)
    assert issubclass(InternalCompilerError, CompileError)
    assert issubclass(PackageError, CompileError)
    assert issubclass(CompileRecoveryError, CompileError)

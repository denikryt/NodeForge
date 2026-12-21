"""Exception types for NodeForge compilation."""

class NFError(Exception):
    """Base exception for NodeForge errors."""


class CompileError(NFError):
    """Raised when a GN script cannot be parsed or compiled into Geometry Nodes."""
    pass

class InternalCompilerError(CompileError):
    """An internal compiler invariant was violated."""


class CompileRecoveryError(CompileError):
    """A failed attempt whose cleanup or publication cannot be reported as clean."""

    def __init__(self, primary_error, cleanup_errors=(), *, phase, completed=(), pending=()):
        """Retain original exceptions and logical publication progress."""
        self.primary_error = primary_error
        self.cleanup_errors = tuple(cleanup_errors)
        self.phase = phase
        self.completed = tuple(completed)
        self.pending = tuple(pending)
        self.may_have_mutated = True
        detail = "; ".join(str(error) for error in self.cleanup_errors)
        message = f"Compilation {phase} failed: {primary_error}"
        if detail:
            message += f"; cleanup also failed: {detail}"
        if self.completed or self.pending:
            message += f"; completed={self.completed!r}, pending={self.pending!r}"
        super().__init__(message)


__all__ = ["NFError", "CompileError", "InternalCompilerError", "CompileRecoveryError"]

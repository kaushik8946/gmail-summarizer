class AppError(Exception):
    """Expected, user-facing failure. `hint` says how to fix it."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint

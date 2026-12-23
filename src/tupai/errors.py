"""Errors that cross module boundaries."""


class ToolError(Exception):
    """A tool could not do what the model asked. The text goes back to the model."""


class ConfigError(Exception):
    """The configuration cannot be used. The text goes to the person."""

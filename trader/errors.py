class TraderError(Exception):
    """A problem the user can understand and act on. The message is shown as it is."""
    unbilled = False  # an AI provider turned the request away before doing any work

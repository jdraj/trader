class TraderError(Exception):
    """A problem the user can understand and act on. The message is shown as it is."""
    unbilled = False  # an AI provider turned the request away before doing any work
    filtered = False  # the AI provider's content filter refused something it was sent
    code = 0  # the HTTP status an AI provider answered with, where it matters

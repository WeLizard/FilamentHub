"""Expected Edge runtime failures."""


class EdgeError(Exception):
    """Base class for an actionable runtime failure."""


class ConfigurationError(EdgeError):
    """The local runtime configuration is invalid."""


class StateError(EdgeError):
    """Persistent Edge state cannot be loaded or saved safely."""


class HttpRequestError(EdgeError):
    """An HTTP peer could not satisfy a bounded JSON request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        challenges: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        # The ``WWW-Authenticate`` values of a refusal, each as it was sent.
        self.challenges = challenges


class AuthenticationError(HttpRequestError):
    """The FilamentHub bridge token is invalid or revoked."""


class IdentityConflict(HttpRequestError):
    """A snapshot belongs to a different device; retrying it cannot fix the binding."""


class UsageBatchSequenceConflict(HttpRequestError):
    """The server rejected this batch number and returned its next number."""

    def __init__(self, expected_sequence: int) -> None:
        super().__init__("FilamentHub rejected the usage batch sequence", status_code=409)
        self.expected_sequence = expected_sequence


class UsageEventConflict(HttpRequestError):
    """The server rejected a specific event and rolled back the batch."""

    def __init__(
        self,
        code: str,
        event_id: str,
        *,
        retry_with_new_event_id: bool,
        expected_job_sequence: int | None = None,
    ) -> None:
        super().__init__(f"FilamentHub rejected a usage event ({code})", status_code=409)
        self.code = code
        self.event_id = event_id
        self.retry_with_new_event_id = retry_with_new_event_id
        self.expected_job_sequence = expected_job_sequence


class PairingRequired(EdgeError):
    """A new one-time pairing code is required."""


class JobFileError(EdgeError):
    """The file of a finished job could not be read from the printer.

    ``final`` when asking again cannot help. The message goes to the log, as below.
    """

    def __init__(self, message: str, *, final: bool = False) -> None:
        super().__init__(message)
        self.final = final


class ProviderUnavailable(EdgeError):
    """The configured local provider is unavailable or returned invalid data.

    The message is written to the log for the person who runs Edge: a fixed text of ours,
    never an address, a login or words of the printer.
    """

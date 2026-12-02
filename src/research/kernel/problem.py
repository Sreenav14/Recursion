"""RFC 9457 problem details as a transport-neutral exception.

Services raise ``Problem`` without importing any web framework; the API
layer renders it as the problem JSON body it already returns today
(``to_dict`` produces exactly that body shape), and the CLI can render
it as one error line. This is the kernel equivalent of the API's local
``ApiError`` — same fields, same positional order.
"""


class Problem(Exception):
    def __init__(self, status: int, code: str, title: str, detail: str, *,
                 type: str = "about:blank", request_id: str | None = None,
                 errors: list | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.type = type
        self.request_id = request_id
        self.errors = errors

    def to_dict(self, request_id: str | None = None) -> dict:
        """The RFC 9457 body: type/title/status/detail/code/request_id,
        plus ``errors`` only when field errors were supplied."""
        body = {
            "type": self.type,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "code": self.code,
            "request_id": request_id if request_id is not None
                          else (self.request_id or "unknown"),
        }
        if self.errors is not None:
            body["errors"] = self.errors
        return body

"""Opt-in service-to-service trigger for the existing video maintenance worker."""
import hmac
import json
import logging
import re

PATH = "/internal/video-maintenance"


class VideoMaintenanceTrigger:
    def __init__(self, schedule, token, *, enabled=False):
        self.schedule = schedule
        # A separate 256-bit operator-issued secret, never a user bearer or
        # the cursor signing key. Misconfiguration must fail closed.
        self.token = token if (enabled and isinstance(token, str)
                               and re.fullmatch(r"[0-9a-f]{64}", token)) else None

    @staticmethod
    def reply(start_response, status, state, headers=()):
        body = json.dumps({"status": state}, separators=(",", ":")).encode()
        start_response(status, [("Content-Type", "application/json"),
                                ("Content-Length", str(len(body))),
                                ("Cache-Control", "no-store"), *headers])
        return [body]

    def __call__(self, environ, start_response):
        if self.token is None:
            return self.reply(start_response, "404 Not Found", "not_found")
        if environ.get("REQUEST_METHOD") != "POST":
            return self.reply(start_response, "405 Method Not Allowed", "method_not_allowed",
                              (("Allow", "POST"),))
        authorization = environ.get("HTTP_AUTHORIZATION", "")
        expected = "Bearer " + self.token
        if (not isinstance(authorization, str) or len(authorization) != len(expected)
                or not authorization.isascii() or not hmac.compare_digest(authorization, expected)):
            return self.reply(start_response, "401 Unauthorized", "unauthorized")
        # No supplied URL, query, provider name, credentials, or other payload
        # can direct the crawler. It processes only its existing durable jobs.
        if (environ.get("QUERY_STRING") or environ.get("HTTP_TRANSFER_ENCODING")
                or environ.get("CONTENT_LENGTH", "") not in ("", "0")):
            return self.reply(start_response, "400 Bad Request", "unexpected_input")
        try:
            accepted = self.schedule()
        except Exception as error:
            logging.warning("Scheduled video maintenance unavailable=%s", type(error).__name__)
            return self.reply(start_response, "503 Service Unavailable", "unavailable")
        if not accepted:
            # Do not encourage rapid retries; the shared budget is one/hour.
            return self.reply(start_response, "429 Too Many Requests", "cooldown",
                              (("Retry-After", "3600"),))
        return self.reply(start_response, "202 Accepted", "scheduled")

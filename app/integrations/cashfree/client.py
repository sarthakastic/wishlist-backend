"""Low-level HTTP client for Cashfree Payment Gateway.

One pooled httpx.Client per process. Credentials are only ever placed in request
headers; logs contain method, path, HTTP status, Cashfree error code and request id.
"""
import logging
import re
import uuid

import httpx

from app.integrations.payment_gateway import ProviderError

logger = logging.getLogger(__name__)

# PAN-shaped values, emails and long digit runs (phone, account numbers)
_SENSITIVE = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]|[\w.+-]+@[\w.-]+|\d{6,}")


def _mask(text: str) -> str:
    return _SENSITIVE.sub("***", text)[:300]

BASE_URLS = {
    "TEST": "https://sandbox.cashfree.com/pg",
    "PROD": "https://api.cashfree.com/pg",
}

# The request never left this machine, so it is safe to treat as "not sent"
NOT_SENT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)


class CashfreeClient:
    def __init__(
        self,
        *,
        environment: str,
        client_id: str,
        client_secret: str,
        api_version: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None
    ):
        if environment not in BASE_URLS:
            raise ValueError("CASHFREE_ENV must be TEST or PROD")

        self.environment = environment
        self._client_id = client_id
        self._client_secret = client_secret
        self._api_version = api_version
        self._http = httpx.Client(
            base_url=BASE_URLS[environment],
            timeout=timeout,
            transport=transport
        )

    @property
    def client_secret(self) -> str:
        return self._client_secret

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None
    ) -> dict:
        request_id = str(uuid.uuid4())
        headers = {
            "x-client-id": self._client_id,
            "x-client-secret": self._client_secret,
            "x-api-version": self._api_version,
            "x-request-id": request_id,
            "Accept": "application/json",
        }

        try:
            response = self._http.request(
                method, path, params=params, json=json, headers=headers
            )
        except NOT_SENT_ERRORS as exc:
            logger.warning(
                "cashfree %s %s not sent (%s) request_id=%s",
                method, path, type(exc).__name__, request_id
            )
            raise ProviderError("Payment provider is unreachable") from exc
        except httpx.HTTPError as exc:
            # Sent but no reliable answer: the provider may have processed it
            logger.warning(
                "cashfree %s %s outcome unknown (%s) request_id=%s",
                method, path, type(exc).__name__, request_id
            )
            raise ProviderError(
                "Payment provider did not respond", outcome_unknown=True
            ) from exc

        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {"data": body}

        code = body.get("code") if response.is_error else None
        logger.info(
            "cashfree %s %s -> %s%s request_id=%s",
            method, path, response.status_code,
            f" code={code}" if code else "", request_id
        )

        if response.status_code >= 500:
            raise ProviderError(
                "Payment provider error",
                http_status=response.status_code,
                code=code,
                outcome_unknown=True
            )
        if response.is_error:
            # Cashfree's own explanation (e.g. which field it rejected), so failures can
            # be diagnosed from the logs. Masked: messages can echo submitted values.
            logger.warning(
                "cashfree %s %s rejected: status=%s code=%s type=%s message=%r request_id=%s",
                method, path, response.status_code, code, body.get("type"),
                _mask(str(body.get("message") or "")), request_id
            )
            raise ProviderError(
                body.get("message") or "Payment provider rejected the request",
                http_status=response.status_code,
                code=code
            )

        return body

    def close(self) -> None:
        self._http.close()

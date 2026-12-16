"""Low-level HTTP client for Cashfree (Payouts V2 and the Payment Gateway).

One pooled httpx.Client per process. Credentials are only ever placed in request
headers; logs contain method, path, HTTP status, Cashfree error code and request id.
"""
import base64
import logging
import time
import uuid

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.integrations.payout_provider import ProviderError

logger = logging.getLogger(__name__)

BASE_URLS = {
    "TEST": "https://sandbox.cashfree.com/payout",
    "PROD": "https://api.cashfree.com/payout",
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
        public_key_pem: bytes | None = None,
        transport: httpx.BaseTransport | None = None,
        base_urls: dict[str, str] = BASE_URLS
    ):
        if environment not in base_urls:
            raise ValueError("CASHFREE_ENV must be TEST or PROD")

        self.environment = environment
        self._client_id = client_id
        self._client_secret = client_secret
        self._api_version = api_version
        self._public_key = (
            serialization.load_pem_public_key(public_key_pem)
            if public_key_pem else None
        )
        self._http = httpx.Client(
            base_url=base_urls[environment],
            timeout=timeout,
            transport=transport
        )

    @property
    def client_secret(self) -> str:
        return self._client_secret

    def _signature(self) -> str:
        # Documented 2FA signature: RSA-encrypt "<client_id>.<unix_ts>" with the
        # Payouts public key, base64-encoded
        message = f"{self._client_id}.{int(time.time())}".encode()
        encrypted = self._public_key.encrypt(
            message,
            padding.OAEP(
                mgf=padding.MGF1(algorithm=hashes.SHA1()),
                algorithm=hashes.SHA1(),
                label=None
            )
        )
        return base64.b64encode(encrypted).decode()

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
        if self._public_key is not None:
            headers["x-cf-signature"] = self._signature()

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
            raise ProviderError(
                body.get("message") or "Payment provider rejected the request",
                http_status=response.status_code,
                code=code
            )

        return body

    def close(self) -> None:
        self._http.close()

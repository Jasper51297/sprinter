"""Passkey ceremonies (WebAuthn) through the ``webauthn`` package (py_webauthn, Duo Labs).

**Relying party.** The RP ID is the host name of ``SPRINTER_PUBLIC_ORIGIN`` and the expected
origin is that origin exactly; a passkey only works on the origin it was registered on. Without
``SPRINTER_PUBLIC_ORIGIN``, only a request to ``localhost`` (any port, for local testing) gets a
relying party, taken from its ``Host`` header; any other host gets none, and the passkey routes
answer 503 (``not-configured``).

**Options.** Registration asks for a discoverable credential (resident key required), user
verification required and attestation ``none``, with the account's existing passkeys excluded.
Authentication requires user verification; sign-in sends no credential list (the browser offers
the passkeys it holds for the site, so no username is needed), step-up lists the account's
passkeys. Options time out after ``CHALLENGE_TTL_S``.

**Challenges** (``Ceremonies``) stay on the server, in memory: 32 random bytes each, with what
the ceremony is for (sign-up, claim, sign-in, a new passkey, step-up), the relying party and,
where it applies, the account, the session, the username and the invite. A finish request is
matched to its challenge through the challenge inside the credential's ``clientDataJSON``; the
challenge is removed at that moment, so it can be finished once, and it expires after five
minutes. The API keeps two stores: one for ceremonies without a session, keyed by client
address, and one for signed-in ceremonies, keyed by account. Each key holds at most
``PER_KEY`` pending challenges (a new one drops that key's oldest), and a store at most
``MAX_PENDING``: when it is full of live challenges a new one is refused (``CeremoniesFull``),
never another key's dropped.

**Verification** checks the challenge, origin, RP ID hash, user presence and user verification,
the attestation (registration) or the signature with the stored public key and the signature
counter (authentication). Any failure is ``PasskeyError``; its message never includes the
credential or what the library said about it.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, parse_client_data_json
from webauthn.helpers.options_to_json_dict import options_to_json_dict
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorSelectionCriteria,
    CredentialDeviceType,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

CHALLENGE_TTL_S = 300
MAX_PENDING = 10_000
PER_KEY = 4
RP_NAME = "Sprinter"

CeremonyKind = Literal["signup", "claim", "signin", "register", "step-up"]


class PasskeyError(Exception):
    """A credential did not verify (or could not be read)."""


class CeremoniesFull(Exception):
    """The store holds ``MAX_PENDING`` live challenges."""


@dataclass(frozen=True, slots=True)
class RelyingParty:
    id: str
    """The RP ID: the site's host name."""
    origin: str
    """The exact origin (``https://host[:port]``) the browser reports."""


def relying_party(public_origin: str | None, scheme: str, host: str | None) -> RelyingParty | None:
    """The relying party for a request; None when the server cannot name one safely."""
    if public_origin and public_origin.strip():
        parts = urlsplit(public_origin.strip().rstrip("/"))
        if parts.scheme in ("https", "http") and parts.hostname and not parts.path:
            return RelyingParty(parts.hostname, f"{parts.scheme}://{parts.netloc}")
        return None
    if host is None:
        return None
    name, _, port = host.partition(":")
    if name != "localhost" or (port and not port.isdigit()) or scheme not in ("http", "https"):
        return None
    return RelyingParty("localhost", f"{scheme}://{host}")


@dataclass(frozen=True, slots=True)
class Pending:
    """A ceremony waiting for its finish request."""

    kind: CeremonyKind
    challenge: bytes
    expires: float
    rp: RelyingParty
    account_id: str | None = None
    session_hash: str | None = None
    username: str | None = None
    user_handle: bytes | None = None
    invite_hash: str | None = None


class Ceremonies:
    """Pending challenges, single use, ``CHALLENGE_TTL_S`` each, at most ``per_key`` per key and
    ``max_pending`` in all. Thread-safe."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_pending: int = MAX_PENDING,
        per_key: int = PER_KEY,
    ) -> None:
        self._clock = clock
        self._max = max_pending
        self._per_key = per_key
        self._pending: OrderedDict[bytes, tuple[str, Pending]] = OrderedDict()
        self._by_key: dict[str, list[bytes]] = {}
        self._lock = threading.Lock()

    def _drop(self, challenge: bytes) -> Pending | None:
        found = self._pending.pop(challenge, None)
        if found is None:
            return None
        key, pending = found
        mine = self._by_key.get(key)
        if mine is not None:
            mine.remove(challenge)
            if not mine:
                del self._by_key[key]
        return pending

    def start(self, kind: CeremonyKind, rp: RelyingParty, *, key: str, **data: Any) -> Pending:
        """A new challenge for ``key`` (a client address or an account id)."""
        challenge = secrets.token_bytes(32)
        now = self._clock()
        pending = Pending(kind, challenge, now + CHALLENGE_TTL_S, rp, **data)
        with self._lock:
            mine = self._by_key.get(key, [])
            while len(mine) >= self._per_key:
                self._drop(mine[0])
                mine = self._by_key.get(key, [])
            if len(self._pending) >= self._max:
                for old in [c for c, (_, p) in self._pending.items() if p.expires <= now]:
                    self._drop(old)
            if len(self._pending) >= self._max:
                raise CeremoniesFull
            self._pending[challenge] = (key, pending)
            self._by_key.setdefault(key, []).append(challenge)
        return pending

    def take(self, credential: Mapping[str, Any], kind: CeremonyKind) -> Pending | None:
        """The pending ceremony the credential answers (removed); None when there is none of
        this kind, or it expired."""
        challenge = challenge_of(credential)
        if challenge is None:
            return None
        with self._lock:
            pending = self._drop(challenge)
        if pending is None or pending.kind != kind or pending.expires <= self._clock():
            return None
        return pending

    def __len__(self) -> int:
        with self._lock:
            return len(self._pending)


def challenge_of(credential: Mapping[str, Any]) -> bytes | None:
    """The challenge in a credential's ``clientDataJSON`` (not yet verified)."""
    try:
        response = credential.get("response")
        if not isinstance(response, dict):
            return None
        raw = response.get("clientDataJSON")
        if not isinstance(raw, str) or len(raw) > 8192:
            return None
        challenge = parse_client_data_json(base64url_to_bytes(raw)).challenge
    except Exception:  # anything unreadable is "no challenge"
        return None
    return challenge if isinstance(challenge, bytes) and len(challenge) == 32 else None


def credential_id_of(credential: Mapping[str, Any]) -> bytes | None:
    raw = credential.get("rawId")
    if not isinstance(raw, str) or not raw or len(raw) > 2048:
        return None
    try:
        return base64url_to_bytes(raw)
    except Exception:  # not base64url
        return None


def user_handle_of(credential: Mapping[str, Any]) -> bytes | None:
    response = credential.get("response")
    raw = response.get("userHandle") if isinstance(response, dict) else None
    if not isinstance(raw, str) or not raw or len(raw) > 512:
        return None
    try:
        return base64url_to_bytes(raw)
    except Exception:  # not base64url
        return None


def _json(options: Any) -> dict[str, Any]:
    value = options_to_json_dict(options)
    # A round trip through JSON gives plain JSON types only.
    result: dict[str, Any] = json.loads(json.dumps(value))
    return result


def registration_options(
    pending: Pending, username: str, user_handle: bytes, exclude: Sequence[bytes]
) -> dict[str, Any]:
    options = generate_registration_options(
        rp_id=pending.rp.id,
        rp_name=RP_NAME,
        user_name=username,
        user_id=user_handle,
        user_display_name=username,
        challenge=pending.challenge,
        timeout=CHALLENGE_TTL_S * 1000,
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=c) for c in exclude],
    )
    return _json(options)


def authentication_options(pending: Pending, allow: Sequence[bytes] = ()) -> dict[str, Any]:
    options = generate_authentication_options(
        rp_id=pending.rp.id,
        challenge=pending.challenge,
        timeout=CHALLENGE_TTL_S * 1000,
        allow_credentials=[PublicKeyCredentialDescriptor(id=c) for c in allow],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    return _json(options)


@dataclass(frozen=True, slots=True)
class NewPasskey:
    credential_id: bytes
    public_key: bytes
    sign_count: int
    backed_up: bool


def verify_registration(pending: Pending, credential: Mapping[str, Any]) -> NewPasskey:
    try:
        verified = verify_registration_response(
            credential=dict(credential),
            expected_challenge=pending.challenge,
            expected_rp_id=pending.rp.id,
            expected_origin=pending.rp.origin,
            require_user_presence=True,
            require_user_verification=True,
        )
    except Exception as exc:  # the library's message may quote the credential
        raise PasskeyError(type(exc).__name__) from None
    return NewPasskey(
        credential_id=bytes(verified.credential_id),
        public_key=bytes(verified.credential_public_key),
        sign_count=int(verified.sign_count),
        backed_up=bool(verified.credential_backed_up)
        or verified.credential_device_type == CredentialDeviceType.MULTI_DEVICE,
    )


@dataclass(frozen=True, slots=True)
class Assertion:
    sign_count: int
    backed_up: bool


def verify_assertion(
    pending: Pending, credential: Mapping[str, Any], public_key: bytes, sign_count: int
) -> Assertion:
    try:
        verified = verify_authentication_response(
            credential=dict(credential),
            expected_challenge=pending.challenge,
            expected_rp_id=pending.rp.id,
            expected_origin=pending.rp.origin,
            credential_public_key=public_key,
            credential_current_sign_count=sign_count,
            require_user_verification=True,
        )
    except Exception as exc:  # the library's message may quote the credential
        raise PasskeyError(type(exc).__name__) from None
    return Assertion(
        sign_count=int(verified.new_sign_count), backed_up=bool(verified.credential_backed_up)
    )

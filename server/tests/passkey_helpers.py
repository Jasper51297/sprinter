"""A software passkey authenticator for the tests, so the server's real WebAuthn verification runs.

``SoftAuthenticator`` holds P-256 keys (ES256) per credential, like a phone's passkey store. Its
``create`` answers registration options with a ``none`` attestation, and ``get`` answers
authentication options with a signed assertion, both in the JSON form a browser's
``PublicKeyCredential.toJSON()`` gives. Options select the credential the way a browser does:
``allowCredentials`` when the server lists some, else any credential for the RP ID
(discoverable). Flags, origin and RP ID can be changed per call to test refusals.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass, field
from typing import Any

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

UP, UV, BE, BS, AT = 0x01, 0x04, 0x08, 0x10, 0x40


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass
class Credential:
    credential_id: bytes
    key: ec.EllipticCurvePrivateKey
    rp_id: str
    user_handle: bytes
    sign_count: int = 0


@dataclass
class SoftAuthenticator:
    origin: str = "https://sprinter.example.org"
    synced: bool = False
    """A synced passkey: backup flags set, and its signature counter stays 0."""
    credentials: dict[bytes, Credential] = field(default_factory=dict)

    def create(
        self,
        options: dict[str, Any],
        *,
        uv: bool = True,
        origin: str | None = None,
        rp_id: str | None = None,
        challenge: str | None = None,
    ) -> dict[str, Any]:
        public_key = options.get("publicKey", options)
        rp = rp_id or public_key["rp"]["id"]
        key = ec.generate_private_key(ec.SECP256R1())
        numbers = key.public_key().public_numbers()
        cose = cbor2.dumps(
            {
                1: 2,
                3: -7,
                -1: 1,
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )
        credential_id = os.urandom(16)
        flags = UP | AT | (UV if uv else 0) | ((BE | BS) if self.synced else 0)
        auth_data = (
            hashlib.sha256(rp.encode()).digest()
            + bytes([flags])
            + struct.pack(">I", 0)
            + bytes(16)  # AAGUID: none
            + struct.pack(">H", len(credential_id))
            + credential_id
            + cose
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        client_data = json.dumps(
            {
                "type": "webauthn.create",
                "challenge": challenge or public_key["challenge"],
                "origin": origin or self.origin,
                "crossOrigin": False,
            }
        ).encode()
        self.credentials[credential_id] = Credential(
            credential_id, key, rp, unb64url(public_key["user"]["id"])
        )
        return {
            "id": b64url(credential_id),
            "rawId": b64url(credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url(client_data),
                "attestationObject": b64url(attestation),
                "transports": ["internal", "hybrid"],
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

    def pick(self, public_key: dict[str, Any]) -> Credential:
        allowed = [unb64url(c["id"]) for c in public_key.get("allowCredentials") or []]
        rp = public_key["rpId"]
        for credential in reversed(list(self.credentials.values())):
            if credential.rp_id == rp and (not allowed or credential.credential_id in allowed):
                return credential
        raise LookupError("no passkey for this site")

    def get(
        self,
        options: dict[str, Any],
        *,
        credential: Credential | None = None,
        uv: bool = True,
        origin: str | None = None,
        tamper: bool = False,
        user_handle: bytes | None = None,
    ) -> dict[str, Any]:
        public_key = options.get("publicKey", options)
        chosen = credential or self.pick(public_key)
        if not self.synced:
            chosen.sign_count += 1
        flags = UP | (UV if uv else 0) | ((BE | BS) if self.synced else 0)
        auth_data = (
            hashlib.sha256(chosen.rp_id.encode()).digest()
            + bytes([flags])
            + struct.pack(">I", chosen.sign_count)
        )
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": public_key["challenge"],
                "origin": origin or self.origin,
                "crossOrigin": False,
            }
        ).encode()
        signed = auth_data + hashlib.sha256(client_data).digest()
        signature = chosen.key.sign(signed, ec.ECDSA(hashes.SHA256()))
        if tamper:
            signature = signature[:-1] + bytes([signature[-1] ^ 1])
        return {
            "id": b64url(chosen.credential_id),
            "rawId": b64url(chosen.credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url(client_data),
                "authenticatorData": b64url(auth_data),
                "signature": b64url(signature),
                "userHandle": b64url(user_handle or chosen.user_handle),
            },
            "clientExtensionResults": {},
            "authenticatorAttachment": "platform",
        }

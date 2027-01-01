"""Human-JWT verification tests (SPEC-089 R-2/R-5).

Mirrors platform-gateway's token_verifier test pattern: real RS256 tokens
minted against a generated key, a fake JWKS client returning the public key.
Pins the audience/issuer enforcement and the interactive-human provenance
checks the decide route depends on.
"""

from __future__ import annotations

import unittest
from unittest import mock

import jwt as pyjwt
from cryptography.hazmat.primitives.asymmetric import rsa

from policy_center.core.config import PolicyCenterSettings
from policy_center.services import identity_auth
from policy_center.services.identity_auth import (
    HumanIdentityRequired,
    TokenVerificationError,
    verify_token,
)

ISSUER = "luban-identity-broker"
AUDIENCE = "policy-center"


class HumanTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self) -> None:
        identity_auth.reset_verifier_state()

    def tearDown(self) -> None:
        identity_auth.reset_verifier_state()

    def _mint(self, **claims) -> str:
        payload = {
            "iss": ISSUER,
            "sub": "user-1",
            "username": "alice",
            "roles": ["approver"],
            "aud": [AUDIENCE],
            "authentication_source": "oidc",
            "iat": 1_000_000,
            "exp": 9_999_999_999,
        }
        payload.update(claims)
        return pyjwt.encode(payload, self._key, algorithm="RS256")

    def _verify(self, token: str, *, require_human: bool = True):
        settings = PolicyCenterSettings(
            identity_issuer_url=ISSUER,
            identity_audience=AUDIENCE,
            identity_jwks_url="http://identity/jwks",
        )
        public_key = self._key.public_key()
        fake_client = type(
            "FakeClient",
            (),
            {
                "get_signing_key_from_jwt": lambda _self, _t: type(
                    "K", (), {"key": public_key}
                )()
            },
        )()
        with mock.patch.object(
            identity_auth, "_get_jwks_client", return_value=fake_client
        ):
            return verify_token(settings, token, require_human=require_human)

    def test_valid_human_token_is_accepted(self) -> None:
        identity = self._verify(self._mint())
        self.assertEqual(identity.subject, "user-1")
        self.assertEqual(identity.username, "alice")
        self.assertEqual(identity.roles, ["approver"])
        self.assertIsNone(identity.actor)

    def test_wrong_audience_is_rejected(self) -> None:
        with self.assertRaises(TokenVerificationError) as ctx:
            self._verify(self._mint(aud=["other-service"]))
        self.assertIn("audience", ctx.exception.detail)

    def test_wrong_issuer_is_rejected(self) -> None:
        with self.assertRaises(TokenVerificationError) as ctx:
            self._verify(self._mint(iss="someone-else"))
        self.assertIn("issuer", ctx.exception.detail)

    def test_expired_token_is_rejected(self) -> None:
        with self.assertRaises(TokenVerificationError) as ctx:
            self._verify(self._mint(exp=1_000_001))
        self.assertIn("expired", ctx.exception.detail)

    def test_missing_authentication_source_is_not_human(self) -> None:
        token = self._mint()
        payload = pyjwt.decode(token, options={"verify_signature": False})
        del payload["authentication_source"]
        with self.assertRaises(HumanIdentityRequired):
            self._verify(pyjwt.encode(payload, self._key, algorithm="RS256"))

    def test_delegated_act_claim_is_not_human(self) -> None:
        with self.assertRaises(HumanIdentityRequired):
            self._verify(self._mint(act={"sub": "agent:ci-bot"}))

    def test_dev_subject_is_not_human(self) -> None:
        with self.assertRaises(HumanIdentityRequired):
            self._verify(self._mint(sub="dev"))

    def test_non_string_username_is_not_human(self) -> None:
        with self.assertRaises(HumanIdentityRequired):
            self._verify(self._mint(username=123))

    def test_malformed_roles_is_not_human(self) -> None:
        with self.assertRaises(HumanIdentityRequired):
            self._verify(self._mint(roles="approver"))

    def test_non_human_checks_skip_when_not_required(self) -> None:
        # The cryptographic layer alone accepts a delegated token; the decide
        # route always passes require_human=True (pinned at the route tests).
        identity = self._verify(
            self._mint(act={"sub": "agent:ci-bot"}), require_human=False
        )
        self.assertEqual(identity.actor, "agent:ci-bot")


if __name__ == "__main__":
    unittest.main()
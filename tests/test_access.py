import time
import unittest
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from moodle_mcp import access, server, transport
from test_transport import ACCEPT, INITIALIZE, env

TEAM = "https://team.cloudflareaccess.com"
AUD = "aud-tag"


def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


KEY, OTHER_KEY = rsa_key(), rsa_key()


class FakeJwks:
    """Stands in for PyJWKClient: knows only KEY, by kid "k1"."""

    def get_signing_key_from_jwt(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        if kid != "k1":
            raise jwt.PyJWKClientError(f'Unable to find a signing key that matches: "{kid}"')
        return type("SigningKey", (), {"key": KEY.public_key()})()


def token(key=KEY, kid="k1", algorithm="RS256", **overrides):
    now = int(time.time())
    claims = {"iss": TEAM, "aud": [AUD], "exp": now + 300, "nbf": now - 10, "iat": now - 10,
              "email": "me@example.com", "sub": "user-1", "type": "app", **overrides}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})


class AccessConfigTests(unittest.TestCase):
    def resolve(self, values, with_access=True):
        with env(values, with_access=with_access):
            return access.resolve_access_config()

    def test_required_by_default(self):
        with self.assertRaisesRegex(ValueError, "requires Cloudflare Access"):
            self.resolve({}, with_access=False)
        with self.assertRaises(ValueError):
            self.resolve({"MOODLE_MCP_CF_ACCESS_AUD": ""})

    def test_normalization(self):
        config = self.resolve({"MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN": " https://Team.cloudflareaccess.com/ ",
                               "MOODLE_MCP_CF_ACCESS_AUD": "a, b",
                               "MOODLE_MCP_CF_ACCESS_ALLOWED_EMAILS": "Me@Example.com"})
        self.assertEqual(config.team_domain, TEAM)
        self.assertEqual(config.certs_url, TEAM + "/cdn-cgi/access/certs")
        self.assertEqual(config.audiences, ("a", "b"))
        self.assertEqual(config.allowed_emails, {"me@example.com"})

    def test_invalid_team_domain(self):
        for value in ("http://team.cloudflareaccess.com", "team.cloudflareaccess.com/path"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.resolve({"MOODLE_MCP_CF_ACCESS_TEAM_DOMAIN": value})

    def test_disable_flag(self):
        for value in ("true", "1", "yes"):
            self.assertIsNone(self.resolve({"MOODLE_MCP_CF_ACCESS_DISABLED": value}, with_access=False))
        # "false" (or unset) keeps verification on and requires the settings.
        self.assertIsNotNone(self.resolve({"MOODLE_MCP_CF_ACCESS_DISABLED": "false"}))
        with self.assertRaises(ValueError):
            self.resolve({"MOODLE_MCP_CF_ACCESS_DISABLED": "false"}, with_access=False)
        with self.assertRaises(ValueError):
            self.resolve({"MOODLE_MCP_CF_ACCESS_DISABLED": "maybe"})

    def test_disabled_on_public_bind(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0", "MOODLE_MCP_ALLOWED_HOSTS": "moodle.example.com",
                  "MOODLE_MCP_CF_ACCESS_DISABLED": "true"}, with_access=False):
            config = transport.resolve_http_config()
        self.assertIsNone(config.cf_access)

    def test_public_http_config_has_access(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0", "MOODLE_MCP_ALLOWED_HOSTS": "moodle.example.com"}):
            config = transport.resolve_http_config()
        self.assertEqual(config.cf_access.team_domain, TEAM)


class AccessGateTests(unittest.TestCase):
    emails = frozenset()

    def setUp(self):
        with env({"MOODLE_MCP_HOST": "0.0.0.0", "MOODLE_MCP_ALLOWED_HOSTS": "moodle.example.com"}):
            config = transport.resolve_http_config()
        config = transport.HttpConfig(**{**config.__dict__, "cf_access": access.AccessConfig(
            TEAM, (AUD,), self.emails)})
        verifier = access.AccessVerifier(config.cf_access, jwks_client=FakeJwks())
        self.client = TestClient(transport.build_http_app(server.mcp, config, verifier),
                                 base_url="https://moodle.example.com")
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def post(self, assertion=None):
        headers = dict(ACCEPT)
        if assertion is not None:
            headers["Cf-Access-Jwt-Assertion"] = assertion
        return self.client.post("/mcp", json=INITIALIZE, headers=headers)

    def test_missing_assertion_rejected(self):
        response = self.post()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "unauthorized")

    def test_valid_assertion_accepted(self):
        self.assertEqual(self.post(token()).status_code, 200)

    def test_aud_as_string_accepted(self):
        self.assertEqual(self.post(token(aud=AUD)).status_code, 200)

    def test_invalid_assertions_rejected(self):
        now = int(time.time())
        cases = {
            "garbage": "not-a-jwt",
            "empty": "   ",
            "wrong key": token(key=OTHER_KEY),
            "unknown kid": token(kid="k2"),
            "wrong audience": token(aud=["other-app"]),
            "wrong issuer": token(iss="https://evil.cloudflareaccess.com"),
            "expired": token(exp=now - 3600),
            "not yet valid": token(nbf=now + 3600),
            "missing exp": token(exp=None),
            "hs256 with public key": jwt.encode(
                {"iss": TEAM, "aud": [AUD], "exp": now + 300}, "s" * 32, algorithm="HS256",
                headers={"kid": "k1"}),
        }
        for name, assertion in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.post(assertion).status_code, 401)

    def test_healthz_needs_no_assertion(self):
        self.assertEqual(self.client.get("/healthz").status_code, 200)

    def test_every_other_path_needs_assertion(self):
        self.assertEqual(self.client.get("/anything").status_code, 401)

    def test_token_is_never_logged(self):
        assertion = token(key=OTHER_KEY)
        with self.assertLogs("moodle-mcp", level="WARNING") as logs:
            self.post(assertion)
        self.assertIn("InvalidSignatureError", "\n".join(logs.output))
        self.assertNotIn(assertion, "\n".join(logs.output))

    def test_jwks_unreachable_is_503(self):
        failing = type("Jwks", (), {"get_signing_key_from_jwt": lambda self, t: (_ for _ in ()).throw(
            jwt.PyJWKClientConnectionError("down"))})()
        with patch.object(self.client.app._verifier, "_jwks", failing):
            self.assertEqual(self.post(token()).status_code, 503)


class EmailAllowlistTests(AccessGateTests):
    emails = frozenset({"me@example.com"})

    def test_other_identity_forbidden(self):
        self.assertEqual(self.post(token(email="intruder@example.com")).status_code, 403)

    def test_service_token_without_email_forbidden(self):
        self.assertEqual(self.post(token(email=None, common_name="client.access")).status_code, 403)


if __name__ == "__main__":
    unittest.main()

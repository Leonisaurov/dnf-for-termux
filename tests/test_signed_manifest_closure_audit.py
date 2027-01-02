import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.audit_signed_manifest_closure import AuditError, audit


def row(source, name, version, arch, deb, rpm, rpm_digest):
    return {
        "source": source, "name": name, "version": version,
        "architecture": arch, "deb_sha256": deb,
        "rpm_filename": rpm, "rpm_sha256_signed": rpm_digest,
        "dependencies": [],
    }


class SignedManifestClosureAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.payloads = self.root / "payloads"
        self.payloads.mkdir()
        self.provider_bytes = b"provider rpm bytes"
        self.consumer_bytes = b"consumer rpm bytes"
        self.provider = row("main", "provider", "1", "aarch64",
                            "a" * 64, "provider-1.aarch64.rpm",
                            hashlib.sha256(self.provider_bytes).hexdigest())
        self.consumer = row("main", "consumer", "2", "aarch64",
                            "b" * 64, "consumer-2.aarch64.rpm",
                            hashlib.sha256(self.consumer_bytes).hexdigest())
        self.consumer["dependencies"] = [
            {"source": "main", "name": "provider", "version": "1"}
        ]
        self.manifest = self.root / "manifest.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, rows):
        self.manifest.write_text(json.dumps({"arch": "aarch64", "package_count": len(rows),
                                             "packages": rows}))

    def test_exact_dependency_and_payload_hash_are_distinct_checks(self):
        self.write_manifest([self.provider, self.consumer])
        (self.payloads / self.provider["rpm_filename"]).write_bytes(self.provider_bytes)
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(result["dependency_edges"], 1)
        self.assertEqual(result["unresolved_exact_manifest_dependencies"], [])
        statuses = {Path(x.get("path", x["identity"][1])).name: x["status"]
                    for x in result["package_payloads"]}
        self.assertIn("payload-sha256-match", statuses.values())
        self.assertEqual(result["payload_signatures_verified"], False)

    def test_missing_provider_is_not_inferred_from_name_only(self):
        self.write_manifest([self.consumer])
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(len(result["unresolved_exact_manifest_dependencies"]), 1)

    def test_wrong_source_does_not_satisfy_dependency(self):
        wrong = dict(self.provider, source="other")
        self.write_manifest([wrong, self.consumer])
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(len(result["unresolved_exact_manifest_dependencies"]), 1)

    def test_wrong_version_does_not_satisfy_dependency(self):
        wrong = dict(self.provider, version="2")
        self.write_manifest([wrong, self.consumer])
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(len(result["unresolved_exact_manifest_dependencies"]), 1)

    def test_wrong_architecture_does_not_satisfy_dependency(self):
        wrong = dict(self.provider, architecture="x86_64")
        self.write_manifest([wrong, self.consumer])
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(len(result["unresolved_exact_manifest_dependencies"]), 1)

    def test_wrong_payload_bytes_are_reported_not_accepted(self):
        self.write_manifest([self.provider])
        (self.payloads / self.provider["rpm_filename"]).write_bytes(b"tampered")
        result = audit(self.manifest, [self.payloads])
        self.assertEqual(result["package_payloads"][0]["status"], "payload-sha256-mismatch")

    def test_duplicate_identity_rejected(self):
        self.write_manifest([self.provider, self.provider])
        with self.assertRaises(AuditError):
            audit(self.manifest, [self.payloads])


if __name__ == "__main__":
    unittest.main()

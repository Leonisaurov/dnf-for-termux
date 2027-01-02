import hashlib
import json
import tempfile
import unittest
from pathlib import Path
import struct

from scripts.audit_signed_manifest_closure import AuditError, audit
from scripts.rpm_readonly_header import RPMHeaderError, read_rpm_header


def row(source, name, version, arch, deb, rpm, rpm_digest):
    return {
        "source": source, "name": name, "version": version,
        "architecture": arch, "deb_sha256": deb,
        "rpm_filename": rpm, "rpm_sha256_signed": rpm_digest,
        "dependencies": [],
    }


def _header(entries):
    store = bytearray()
    index = bytearray()
    for tag, kind, values in entries:
        offset = len(store)
        if kind in (6, 8):
            for value in values:
                store.extend(value.encode() + b"\x00")
        elif kind == 4:
            for value in values:
                store.extend(struct.pack(">I", value))
        index.extend(struct.pack(">IIII", tag, kind, offset, len(values)))
    return (b"\x8e\xad\xe8\x01\x00\x00\x00\x00"
            + struct.pack(">II", len(entries), len(store)) + index + store)


def _rpm_fixture(name="consumer", requires=None):
    lead = b"\xed\xab\xee\xdb" + bytes(92)
    empty_header = b"\x8e\xad\xe8\x01\x00\x00\x00\x00" + bytes(8)
    requires = requires or []
    main = _header([
        (1000, 6, [name]), (1001, 6, ["2"]),
        (1002, 6, ["0"]), (1022, 6, ["aarch64"]),
        (1049, 8, [item[0] for item in requires]),
        (1050, 8, [item[1] for item in requires]),
        (1048, 4, [item[2] for item in requires]),
        (1047, 8, [name, f"{name}-virtual"]),
        (1113, 8, ["2-0", "2-0"]), (1112, 4, [0, 0]),
    ])
    return lead + empty_header + main


class SignedManifestClosureAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.payloads = self.root / "payloads"
        self.payloads.mkdir()
        self.provider_bytes = _rpm_fixture("provider")
        self.consumer_bytes = _rpm_fixture("consumer", [("provider", "1-0", 12),
                                                          ("rpmlib(CompressedFileNames)", "", 0)])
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

    def test_readonly_rpm_header_extracts_requires_and_provides(self):
        path = self.payloads / "fixture.rpm"
        path.write_bytes(_rpm_fixture("consumer", [("provider", "1-0", 12),
                                                     ("rpmlib(CompressedFileNames)", "", 0)]))
        header = read_rpm_header(path)
        self.assertEqual(header["name"], "consumer")
        self.assertEqual(header["architecture"], "aarch64")
        self.assertEqual([x["name"] for x in header["requires"]],
                         ["provider", "rpmlib(CompressedFileNames)"])
        self.assertEqual(header["requires"][0]["version"], "1-0")
        self.assertEqual([x["name"] for x in header["provides"]],
                         ["consumer", "consumer-virtual"])

    def test_readonly_rpm_header_rejects_truncation(self):
        path = self.payloads / "truncated.rpm"
        path.write_bytes(b"\xed\xab\xee\xdb" + bytes(92) + b"short")
        with self.assertRaises(RPMHeaderError):
            read_rpm_header(path)


if __name__ == "__main__":
    unittest.main()

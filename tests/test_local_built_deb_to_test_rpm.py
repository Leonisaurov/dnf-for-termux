import unittest

from scripts.convert_local_built_deb_to_test_rpm import validate, validate_payload_manifest


class LocalBuiltDebQualificationTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 64
        self.fields = {"Package": "rpm", "Version": "4.18.1-5", "Architecture": "x86_64",
                       "Depends": "file, libarchive"}
        self.provenance = {"trust": "local-build-test-only", "termux_packages_commit": "b" * 40,
                           "package": "rpm", "version": "4.18.1-5", "architecture": "x86_64",
                           "deb_sha256": self.sha, "depends": "file, libarchive"}
        self.manifest = {"deb_sha256": self.sha,
                         "identity": {"Package": "rpm", "Version": "4.18.1-5", "Architecture": "x86_64"},
                         "files": [{"path": "data/data/com.termux/files/usr/bin/rpm", "type": "file",
                                    "mode": 493, "size": 1, "sha256": "c" * 64}]}

    def test_accepts_bound_local_build(self):
        validate(self.sha, self.fields, self.manifest, self.provenance, self.sha)

    def test_accepts_architecture_matched_arm64_local_build(self):
        fields = {**self.fields, "Architecture": "aarch64"}
        provenance = {**self.provenance, "architecture": "aarch64"}
        manifest = {**self.manifest, "identity": {**self.manifest["identity"], "Architecture": "aarch64"}}
        validate(self.sha, fields, manifest, provenance, self.sha)

    def test_rejects_wrong_deb_digest(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            validate("d" * 64, self.fields, self.manifest, self.provenance, self.sha)

    def test_rejects_missing_payload_manifest(self):
        with self.assertRaisesRegex(ValueError, "missing or empty"):
            validate(self.sha, self.fields, {**self.manifest, "files": []}, self.provenance, self.sha)

    def test_rejects_changed_dependency_field(self):
        with self.assertRaisesRegex(ValueError, "dependency field"):
            validate(self.sha, {**self.fields, "Depends": "file"}, self.manifest, self.provenance, self.sha)

    def test_rejects_upstream_trust_claim(self):
        with self.assertRaisesRegex(ValueError, "local test build"):
            validate(self.sha, self.fields, self.manifest,
                     {**self.provenance, "trust": "upstream-signed-apt"}, self.sha)

    def test_rejects_changed_payload_manifest(self):
        actual = self.manifest["files"]
        changed = [{**actual[0], "sha256": "e" * 64}]
        with self.assertRaisesRegex(ValueError, "payload differs"):
            validate_payload_manifest(changed, self.manifest)


if __name__ == "__main__":
    unittest.main()

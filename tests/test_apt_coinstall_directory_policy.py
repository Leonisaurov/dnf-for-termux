import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "verify_apt_coinstall_directory_policy", ROOT / "scripts/verify-apt-coinstall-directory-policy.py"
)
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)
EXTEND_SPEC = importlib.util.spec_from_file_location(
    "extend_apt_source_inventory", ROOT / "scripts/extend-apt-source-inventory.py"
)
EXTEND = importlib.util.module_from_spec(EXTEND_SPEC)
EXTEND_SPEC.loader.exec_module(EXTEND)


class CoinstallDirectoryPolicyTests(unittest.TestCase):
    def claim(self, name, mode, digest):
        return {"source": "termux-main", "name": name, "version": "1", "architecture": "x86_64",
                "deb_sha256": digest, "source_tar_mode": mode}

    def test_active_policy_requires_conflicting_identities_in_selected_closures(self):
        a = self.claim("libelf", "0700", "a" * 64)
        b = self.claim("libdw", "0755", "b" * 64)
        policy = {"schema": 1, "architecture": "x86_64", "source_registry": "fixture",
                  "paths": [{"path": "/prefix/include/elfutils", "claims": [a, b]}]}
        manifest = {"arch": "x86_64", "packages": [
            {key: value for key, value in a.items() if key != "source_tar_mode"},
            {key: value for key, value in b.items() if key != "source_tar_mode"}]}
        active = VERIFY.active_policy(policy, manifest)
        self.assertEqual([row["path"] for row in active["paths"]], ["/prefix/include/elfutils"])
        with self.assertRaisesRegex(ValueError, "claim is absent from signed manifest"):
            VERIFY.active_policy(policy, {"arch": "x86_64", "packages": [manifest["packages"][0]]})
        with self.assertRaisesRegex(ValueError, "absent from selected closures"):
            VERIFY.verify_selected_closures(active, {"arch": "x86_64", "root_closures": []})
        VERIFY.verify_selected_closures(active, {"arch": "x86_64", "root_closures": [
            {"package_identities": [
                {"source": "termux-main", "name": "libelf", "version": "1",
                 "architecture": "x86_64", "sha256": "a" * 64},
                {"source": "termux-main", "name": "libdw", "version": "1",
                 "architecture": "x86_64", "sha256": "b" * 64}]}]})

    def test_tar_mode_parser_distinguishes_0700_and_0755(self):
        self.assertEqual(VERIFY.permission_bits("drwx------"), 0o700)
        self.assertEqual(VERIFY.permission_bits("drwxr-xr-x"), 0o755)
        with self.assertRaisesRegex(ValueError, "expected directory"):
            VERIFY.permission_bits("-rwxr-xr-x")

    def test_supertux_shared_parent_policy_pins_both_exact_source_identities(self):
        policy=json.loads((ROOT / "config/termux-x86-supertux-shared-directory-policy.json").read_text())
        self.assertEqual(policy["architecture"], "x86_64")
        self.assertEqual(len(policy["paths"]), 1)
        row=policy["paths"][0]
        self.assertEqual(row["path"], "/data/data/com.termux/files/usr/share/games")
        claims={(c["source"],c["name"],c["version"],c["architecture"],c["deb_sha256"],c["source_tar_mode"])
                for c in row["claims"]}
        self.assertEqual(claims, {
            ("termux-main","fortune","1.2-2","x86_64","2210e2a43ba1fbe6223ef40e2c1f0e5aee590dc5ceda8675c87e7c53cf41ef20","0700"),
            ("termux-x11","supertux-data","0.7.0.2+really0.7.0.1","all","93f3f550fc41905bce304be0c58cd075861419d36e20aa64c634a712ecd4eb4c","0755"),
        })

    def test_extra_roots_require_complete_unique_current_signed_closures(self):
        snapshot = {"termux-main": {"inrelease_sha256": "a" * 64}}
        base = {"arch": "x86_64", "source_snapshots": snapshot,
                "root_closures": [{"root": {"source": "termux-main", "name": "old",
                    "conversion_key": "old-key"}, "package_identities": [{"conversion_key": "old-key"}],
                    "dependency_edges": []}]}
        fresh = {"arch": "x86_64", "source_snapshots": snapshot, "root_closures": [
            {"root": {"source": "termux-main", "name": "hello", "version": "2",
                "architecture": "x86_64", "sha256": "b" * 64, "conversion_key": "hello-key"},
             "package_identities": [{"conversion_key": "hello-key"}], "dependency_edges": []},
        ]}
        roots = {"schema": 1, "architecture": "x86_64",
                 "roots": [{"source": "termux-main", "name": "hello"}]}
        expanded, evidence = EXTEND.extend(base, fresh, roots)
        self.assertEqual(evidence["selected_root_count"], 2)
        self.assertEqual(evidence["extra_roots"][0]["deb_sha256"], "b" * 64)
        stale = dict(fresh, source_snapshots={"termux-main": {"inrelease_sha256": "c" * 64}})
        with self.assertRaisesRegex(ValueError, "different signed snapshots"):
            EXTEND.extend(base, stale, roots)
        deferred = dict(fresh, root_closures=[dict(fresh["root_closures"][0], deferred=True)])
        with self.assertRaisesRegex(ValueError, "is deferred"):
            EXTEND.extend(base, deferred, roots)


if __name__ == "__main__":
    unittest.main()

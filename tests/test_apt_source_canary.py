import importlib.machinery
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
canary = importlib.machinery.SourceFileLoader(
    "termux_apt_source_canary", str(ROOT / "scripts/termux-apt-source-canary.py")
).load_module()
CONFIG = json.loads((ROOT / "config/termux-apt-sources.json").read_text())


def candidate(source_id, abi, priority, version="1.0", digest="a" * 64):
    return {
        "Package": "shared-name",
        "Version": version,
        "SHA256": digest,
        "_source_id": source_id,
        "_source_abi": abi,
        "_source_priority": priority,
    }


def package(source_id, abi, priority, name, version="1.0", depends="", provides="",
            digest="a" * 64):
    return {
        "Package": name, "Version": version, "Architecture": "aarch64",
        "Size": "1",
        "Depends": depends, "Pre-Depends": "", "Provides": provides,
        "SHA256": digest, "_source_id": source_id, "_source_abi": abi,
        "_source_priority": priority,
    }


class SourcePolicyTests(unittest.TestCase):
    def test_dependency_closure_resolves_exact_version_and_alternative_provide(self):
        source = dict(CONFIG["sources"]["termux-tur-multilib"])
        seed = package("termux-tur-multilib", "bionic", 65, "bin32-iconv",
                       depends="virtual-iconv (>= 1.17) | missing")
        provider = package("termux-tur-multilib", "bionic", 65, "lib32-libiconv",
                           "1.17", provides="virtual-iconv (= 1.17)")
        closure = canary.resolve_dependency_closure(
            "termux-tur-multilib", seed,
            {"termux-tur-multilib": [seed, provider]},
            {"termux-tur-multilib": source}, "aarch64")
        self.assertEqual([item[1]["Package"] for item in closure],
                         ["bin32-iconv", "lib32-libiconv"])

    def test_dependency_closure_rejects_ambiguous_providers(self):
        source = dict(CONFIG["sources"]["termux-tur-multilib"])
        seed = package("termux-tur-multilib", "bionic", 65, "consumer",
                       depends="virtual-iconv (= 1.17)")
        first = package("termux-tur-multilib", "bionic", 65, "provider-a", "1.17",
                        provides="virtual-iconv (= 1.17)", digest="b" * 64)
        second = package("termux-tur-multilib", "bionic", 65, "provider-b", "1.17",
                         provides="virtual-iconv (= 1.17)", digest="c" * 64)
        with self.assertRaisesRegex(canary.CanaryError, "equal-priority"):
            canary.resolve_dependency_closure(
                "termux-tur-multilib", seed,
                {"termux-tur-multilib": [seed, first, second]},
                {"termux-tur-multilib": source}, "aarch64")

    def test_dependency_closure_prefers_native_over_all_multiarc_copy(self):
        source = dict(CONFIG["sources"]["termux-tur-multilib"])
        seed = package("termux-tur-multilib", "bionic", 65, "consumer", depends="libiconv")
        all_copy = package("termux-tur-multilib", "bionic", 65, "libiconv", "1.17",
                           digest="b" * 64)
        all_copy["Architecture"] = "all"
        native_copy = package("termux-tur-multilib", "bionic", 65, "libiconv", "1.17",
                              digest="c" * 64)
        closure = canary.resolve_dependency_closure(
            "termux-tur-multilib", seed,
            {"termux-tur-multilib": [seed, all_copy, native_copy]},
            {"termux-tur-multilib": source}, "aarch64")
        self.assertEqual(closure[1][1]["Architecture"], "aarch64")

    def test_debian_epoch_is_preserved_in_exact_rpm_requirement(self):
        self.assertEqual(canary.APT.rpm_relation(("epochpkg", "=", "1:0.1-2")),
                         "epochpkg = 1:0.1-2")
        source = dict(CONFIG["sources"]["termux-tur-multilib"])
        seed = package("termux-tur-multilib", "bionic", 65, "consumer",
                       depends="epochpkg (= 1:0.1-2)")
        exact = package("termux-tur-multilib", "bionic", 65, "epochpkg", "1:0.1-2")
        no_epoch = package("termux-tur-multilib", "bionic", 65, "epochpkg", "0.1-2",
                           digest="c" * 64)
        closure = canary.resolve_dependency_closure(
            "termux-tur-multilib", seed,
            {"termux-tur-multilib": [seed, exact, no_epoch]},
            {"termux-tur-multilib": source}, "aarch64")
        self.assertEqual(closure[1][1]["Version"], "1:0.1-2")

    def test_selection_consistency_rejects_conflicting_versions_and_abis(self):
        bionic = package("termux-x11", "bionic", 90, "shared", "1.0", digest="b" * 64)
        newer = package("termux-root", "bionic", 80, "shared", "2.0", digest="c" * 64)
        with self.assertRaisesRegex(canary.CanaryError, "incompatible selected versions"):
            canary.validate_selection_consistency(
                [("termux-x11", bionic), ("termux-root", newer)], CONFIG["sources"])
        glibc = package("termux-glibc", "glibc", 85, "shared", "1.0", digest="b" * 64)
        with self.assertRaisesRegex(canary.CanaryError, "crosses ABI"):
            canary.validate_selection_consistency(
                [("termux-x11", bionic), ("termux-glibc", glibc)], CONFIG["sources"])

    def test_selection_consistency_rejects_multiarch_identity_union(self):
        native = package("termux-tur-multilib", "bionic", 65, "same", "1.0")
        noarch = package("termux-tur-multilib", "bionic", 65, "same", "1.0")
        noarch["Architecture"] = "all"
        with self.assertRaisesRegex(canary.CanaryError, "architectures"):
            canary.validate_selection_consistency(
                [("termux-tur-multilib", native), ("termux-tur-multilib", noarch)],
                CONFIG["sources"])

    def test_final_manifest_records_signed_rpm_digest_and_checks_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rpm_dir = root / "termux-tur-multilib"
            rpm_dir.mkdir()
            rpm_path = rpm_dir / "bin32-iconv-1.17-0.aarch64.rpm"
            rpm_path.write_bytes(b"rpm bytes after rpmsign")
            (root / "source-manifest.json").write_text(json.dumps({
                "schema": 1, "package_count": 1,
                "packages": [{"source": "termux-tur-multilib", "name": "bin32-iconv",
                              "version": "1.17", "rpm_filename": rpm_path.name,
                              "rpm_sha256_unsigned": hashlib.sha256(b"unsigned rpm").hexdigest()}],
            }))
            manifest = canary.finalize_signed_manifest(root)
            record = manifest["packages"][0]
            self.assertEqual(record["rpm_sha256_unsigned"], hashlib.sha256(b"unsigned rpm").hexdigest())
            self.assertEqual(record["rpm_sha256_signed"], hashlib.sha256(rpm_path.read_bytes()).hexdigest())
            canary.verify_signed_manifest(root)
            rpm_path.write_bytes(b"tampered")
            with self.assertRaisesRegex(canary.CanaryError, "checksum mismatch"):
                canary.verify_signed_manifest(root)

    def test_dependency_closure_skips_excluded_architecture_group(self):
        source = dict(CONFIG["sources"]["termux-tur-multilib"])
        seed = package("termux-tur-multilib", "bionic", 65, "bin32-iconv",
                       depends="virtual-iconv [amd64]")
        closure = canary.resolve_dependency_closure(
            "termux-tur-multilib", seed, {"termux-tur-multilib": [seed]},
            {"termux-tur-multilib": source}, "aarch64")
        self.assertEqual(len(closure), 1)

    def test_dependency_closure_prefers_main_for_same_abi(self):
        x11 = dict(CONFIG["sources"]["termux-x11"])
        seed = package("termux-x11", "bionic", 90, "xorg-client", depends="libx11")
        main = package("termux-main", "bionic", 100, "libx11", "1.0", digest="b" * 64)
        x11_copy = package("termux-x11", "bionic", 90, "libx11", "2.0", digest="c" * 64)
        closure = canary.resolve_dependency_closure(
            "termux-x11", seed,
            {"termux-x11": [seed, x11_copy], "termux-main": [main]},
            CONFIG["sources"], "aarch64")
        self.assertEqual(closure[1][1]["_source_id"], "termux-main")

    def test_dependency_closure_rejects_unlisted_abi_and_version_fallback(self):
        glibc = dict(CONFIG["sources"]["termux-glibc"])
        seed = package("termux-glibc", "glibc", 85, "glibc-app", depends="libx11 (= 9)")
        bionic = package("termux-main", "bionic", 100, "libx11", "1.0")
        with self.assertRaisesRegex(canary.CanaryError, "cannot resolve"):
            canary.resolve_dependency_closure(
                "termux-glibc", seed,
                {"termux-glibc": [seed], "termux-main": [bionic]},
                CONFIG["sources"], "aarch64")

    def test_source_index_rejects_traversal_filename_before_download(self):
        record = ("Package: escape\nVersion: 1.0\nArchitecture: aarch64\n"
                  "Filename: pool/../escape.deb\nSHA256: " + "a" * 64 + "\n\n")
        verified = {"index_relative_path": "main/binary-aarch64/Packages",
                    "index_size": len(record.encode()),
                    "index_sha256": hashlib.sha256(record.encode()).hexdigest()}
        with patch.object(canary, "verified_release", return_value=verified), \
             patch.object(canary, "fetch", return_value=record.encode()):
            with self.assertRaisesRegex(canary.CanaryError, "unsafe package path"):
                canary.source_packages("termux-main", CONFIG["sources"]["termux-main"],
                                        "aarch64", ROOT / "config")

    def test_source_index_retries_a_stale_signed_release_and_accepts_only_matching_pair(self):
        index = ("Package: example\nVersion: 1.0\nArchitecture: aarch64\n"
                 "Filename: pool/example.deb\nSHA256: " + "a" * 64 + "\n\n").encode()
        stale = {"index_relative_path": "main/binary-aarch64/Packages",
                 "index_size": len(index), "index_sha256": "b" * 64}
        current = {**stale, "index_sha256": hashlib.sha256(index).hexdigest()}
        with patch.object(canary, "verified_release", side_effect=[stale, current]) as release, \
             patch.object(canary, "fetch", return_value=index) as fetch:
            records, proof = canary.source_packages("termux-main", CONFIG["sources"]["termux-main"],
                                                    "aarch64", ROOT / "config")
        self.assertEqual(release.call_count, 2)
        self.assertEqual(fetch.call_count, 4)
        self.assertEqual(records[0]["Package"], "example")
        self.assertEqual(proof["index_sha256"], hashlib.sha256(index).hexdigest())

    def test_source_index_still_fails_after_three_signed_pair_mismatches(self):
        index = b"signed but stale index bytes"
        verified = {"index_relative_path": "main/binary-aarch64/Packages",
                    "index_size": len(index), "index_sha256": "b" * 64}
        with patch.object(canary, "verified_release", return_value=verified) as release, \
             patch.object(canary, "fetch", return_value=index) as fetch:
            with self.assertRaisesRegex(canary.CanaryError, "after 3 fresh pairs"):
                canary.source_packages("termux-main", CONFIG["sources"]["termux-main"],
                                        "aarch64", ROOT / "config")
        self.assertEqual(release.call_count, 3)
        self.assertEqual(fetch.call_count, 6)

    def test_source_index_snapshot_is_persisted_and_reused_without_network_refresh(self):
        index = ("Package: example\nVersion: 1.0\nArchitecture: aarch64\n"
                 "Filename: pool/example.deb\nSHA256: " + "a" * 64 + "\n\n").encode()
        signed_release = b"exact signed release bytes"
        verified = {"index_relative_path": "main/binary-aarch64/Packages",
                    "index_size": len(index), "index_sha256": hashlib.sha256(index).hexdigest(),
                    "inrelease_sha256": hashlib.sha256(signed_release).hexdigest(),
                    "key_fingerprint": "a" * 40}
        with tempfile.TemporaryDirectory() as temp:
            snapshots = Path(temp) / "source-snapshots"
            with patch.object(canary, "verified_release", return_value=verified), \
                 patch.object(canary, "fetch", side_effect=[signed_release, index]) as fetch:
                records, _proof = canary.source_packages(
                    "termux-main", CONFIG["sources"]["termux-main"], "aarch64",
                    ROOT / "config", snapshot_dir=snapshots)
            self.assertEqual(records[0]["Package"], "example")
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual((snapshots / "termux-main" / "InRelease").read_bytes(), signed_release)
            self.assertEqual((snapshots / "termux-main" / "Packages").read_bytes(), index)
            with patch.object(canary, "verified_release", return_value=verified), \
                 patch.object(canary, "fetch", side_effect=AssertionError("unexpected network refresh")):
                reused, _proof = canary.source_packages(
                    "termux-main", CONFIG["sources"]["termux-main"], "aarch64",
                    ROOT / "config", snapshot_dir=snapshots, require_existing_snapshot=True)
            self.assertEqual(reused[0]["Package"], "example")

    def test_pipeline_snapshot_mode_fails_closed_when_snapshot_is_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(canary.CanaryError, "snapshot directory is missing"):
                canary.source_packages("termux-main", CONFIG["sources"]["termux-main"],
                    "aarch64", ROOT / "config", snapshot_dir=Path(temp) / "missing",
                    require_existing_snapshot=True)

    def test_dependency_closure_fails_on_equal_priority_conflict(self):
        source = dict(CONFIG["sources"]["termux-x11"])
        source["allowed_dependencies"] = ["termux-x11", "termux-root"]
        seed = package("termux-x11", "bionic", 90, "app", depends="libshared")
        left = package("termux-x11", "bionic", 90, "libshared", "1.0", digest="b" * 64)
        right = package("termux-root", "bionic", 90, "libshared", "1.0", digest="c" * 64)
        sources = {"termux-x11": source, "termux-root": source}
        with self.assertRaisesRegex(canary.CanaryError, "equal-priority"):
            canary.resolve_dependency_closure(
                "termux-x11", seed,
                {"termux-x11": [seed, left], "termux-root": [right]},
                sources, "aarch64")

    def test_main_priority_wins_same_abi_dependency_collision(self):
        source = CONFIG["sources"]["termux-x11"]
        picked = canary.choose_dependency(source, "shared-name", [
            candidate("termux-x11", "bionic", 90, "2.0", "b" * 64),
            candidate("termux-main", "bionic", 100, "1.0", "a" * 64),
        ])
        self.assertEqual(picked["_source_id"], "termux-main")

    def test_equal_priority_different_version_or_checksum_fails_closed(self):
        source = dict(CONFIG["sources"]["termux-x11"])
        source["allowed_dependencies"] = ["termux-x11", "termux-root"]
        with self.assertRaisesRegex(canary.CanaryError, "equal-priority"):
            canary.choose_dependency(source, "shared-name", [
                candidate("termux-x11", "bionic", 90, "1.0", "a" * 64),
                candidate("termux-root", "bionic", 90, "2.0", "b" * 64),
            ])

    def test_glibc_dependencies_cannot_resolve_from_bionic_by_default(self):
        source = CONFIG["sources"]["termux-glibc"]
        bionic = candidate("termux-main", "bionic", 100)
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [bionic])

    def test_bionic_dependency_cannot_resolve_from_glibc(self):
        source = CONFIG["sources"]["termux-x11"]
        glibc = candidate("termux-glibc", "glibc", 85)
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [glibc])

    def test_glibc_bionic_crossing_is_limited_to_pinned_allowlist(self):
        source = CONFIG["sources"]["termux-glibc"]
        bash = candidate("termux-main", "bionic", 100)
        bash["Package"] = "bash"
        self.assertEqual(canary.choose_dependency(source, "bash", [bash]), bash)
        not_allowed = candidate("termux-main", "bionic", 100)
        not_allowed["Package"] = "glibc"
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "glibc", [not_allowed])

    def test_dependency_versions_are_not_relaxed(self):
        source = CONFIG["sources"]["termux-x11"]
        main = candidate("termux-main", "bionic", 100, "1.0")
        optional = candidate("termux-x11", "bionic", 90, "2.0", "b" * 64)
        self.assertEqual(
            canary.choose_dependency(source, "shared-name", [main, optional], ">=", "2.0"),
            optional,
        )
        with self.assertRaisesRegex(canary.CanaryError, "no dependency candidate"):
            canary.choose_dependency(source, "shared-name", [main], ">=", "2.0")

    def test_source_conflict_report_preserves_versions_and_main_priority(self):
        sources = CONFIG["sources"]
        indexes = {
            "termux-main": [candidate("termux-main", "bionic", 100, "2.0", "b" * 64)],
            "termux-tur": [candidate("termux-tur", "bionic", 70, "1.0", "a" * 64)],
        }
        conflict = canary.source_conflicts(indexes, sources)[0]
        self.assertEqual(conflict["name"], "shared-name")
        self.assertEqual([x["version"] for x in conflict["candidates"]], ["2.0", "1.0"])
        self.assertEqual(conflict["preferred_within_abi"]["bionic"], "termux-main")

    def test_registry_contains_all_current_tur_components_and_no_pacman_inputs(self):
        sources = CONFIG["sources"]
        tur = {sid for sid in sources if sid.startswith("termux-tur")}
        self.assertEqual(tur, {
            "termux-tur", "termux-tur-continuous", "termux-tur-hacking",
            "termux-tur-multilib", "termux-tur-nightly", "termux-tur-on-device",
        })
        self.assertFalse(any(source["format"] == "pacman" for source in sources.values()))

    def test_relative_work_paths_become_absolute_before_rpmbuild(self):
        with tempfile.TemporaryDirectory() as temp:
            old_cwd = Path.cwd()
            root = Path(temp)
            config = {
                "source_registry": "fixture",
                "sources": {
                    "termux-main": {"priority": 100, "abi": "bionic",
                                    "base_url": "https://example.test", "trust": "official"},
                    "termux-x11": {"priority": 90, "abi": "bionic", "trust": "official",
                                   "base_url": "https://example.test"},
                },
            }
            package_bytes = b"signed fixture deb"
            package = {
                "Package": "xorg-fonts-alias", "Version": "1.0.6",
                "Architecture": "all", "Filename": "pool/xorg-fonts-alias.deb",
                "Size": "17",
                "SHA256": hashlib.sha256(package_bytes).hexdigest(),
                "Depends": "", "Pre-Depends": "", "_source_id": "termux-x11",
                "_source_abi": "bionic", "_source_priority": 90,
            }
            bootstrap_package = {
                "Package": "perl", "Version": "5.44.0", "Architecture": "all",
                "Filename": "pool/perl.deb", "Size": "17",
                "SHA256": hashlib.sha256(package_bytes).hexdigest(),
                "Depends": "", "Pre-Depends": "", "_source_id": "termux-main",
                "_source_abi": "bionic", "_source_priority": 100,
            }
            plan = {"arch": "aarch64", "inventory_sources": ["termux-main"],
                    "packages": {"termux-x11": ["xorg-fonts-alias"]},
                    "bootstrap_roots": {"termux-main": ["perl"]}}
            (root / "config").mkdir()
            (root / "config" / "sources.json").write_text(json.dumps(config))
            (root / "config" / "plan.json").write_text(json.dumps(plan))
            def source_packages(sid, source, arch, config_dir):
                return ([package] if sid == "termux-x11" else [bootstrap_package],
                        {"key_fingerprint": "fixture", "packages": 1})
            def write_rpm(pkg, deb, output, work, arch):
                self.assertTrue(work.is_absolute())
                rpm_path = output / "fixture.rpm"
                rpm_path.write_bytes(b"fixture rpm")
                return rpm_path
            try:
                os.chdir(root)
                with patch.object(canary, "source_packages", source_packages), \
                     patch.object(canary, "fetch", return_value=package_bytes), \
                     patch.object(canary.APT, "write_rpm", write_rpm):
                    report = canary.run_canary(
                        Path("config/sources.json"), Path("config/plan.json"),
                        "aarch64", Path("work"), Path("out"),
                    )
                    plan["max_packages"] = 0
                    (root / "config" / "plan.json").write_text(json.dumps(plan))
                    with self.assertRaisesRegex(canary.CanaryError, "positive integers"):
                        canary.run_canary(
                            Path("config/sources.json"), Path("config/plan.json"),
                            "aarch64", Path("work"), Path("out"),
                        )
                    plan["max_packages"] = 2
                    package["Size"] = "-1"
                    (root / "config" / "plan.json").write_text(json.dumps(plan))
                    with self.assertRaisesRegex(canary.CanaryError, "non-positive Size"):
                        canary.run_canary(
                            Path("config/sources.json"), Path("config/plan.json"),
                            "aarch64", Path("work"), Path("out"),
                        )
                    plan["packages"] = {"termux-main": ["perl"]}
                    plan.pop("bootstrap_roots")
                    (root / "config" / "plan.json").write_text(json.dumps(plan))
                    with self.assertRaisesRegex(canary.CanaryError, "optional sources only"):
                        canary.run_canary(
                            Path("config/sources.json"), Path("config/plan.json"),
                            "aarch64", Path("work"), Path("out"),
                        )
                self.assertEqual(report["packages"][0]["source"], "termux-x11")
                self.assertEqual(report["package_count"], 2)
                self.assertEqual(report["deb_download_bytes"], 34)
                self.assertTrue((root / "out/termux-x11/fixture.rpm").is_file())
                self.assertTrue((root / "out/termux-main/fixture.rpm").is_file())
            finally:
                os.chdir(old_cwd)

    def test_canary_plan_is_optional_and_source_bounded(self):
        plan = json.loads((ROOT / "config/termux-source-canary.json").read_text())
        self.assertEqual(set(plan["packages"]), {
            "termux-x11", "termux-root", "termux-tur", "termux-glibc",
            "termux-tur-continuous", "termux-tur-multilib", "termux-tur-on-device",
            "termux-tur-hacking", "termux-tur-nightly",
        })
        self.assertIn("termux-main", plan["inventory_sources"])
        self.assertEqual(CONFIG["sources"]["termux-main"]["priority"], 100)
        self.assertTrue(all(CONFIG["sources"][sid]["priority"] < 100 for sid in plan["packages"]))


if __name__ == "__main__":
    unittest.main()

import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "prepare-termux-base-overlap-batch.py"
SPEC = importlib.util.spec_from_file_location("prepare_termux_base_overlap_batch", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def fixture():
    names = sorted(MODULE.REMAINING_NAMES)
    packages = []
    source_rows = []
    for i, name in enumerate(names):
        version = f"1.{i}"
        arch = "all" if name == "termux-keyring" else "x86_64"
        digest = f"{i + 1:064x}"
        row = {"name": name, "version": version, "architecture": arch,
               "sha256": digest, "filename": f"pool/main/{name}_{version}_{arch}.deb", "size": 100+i}
        packages.append({"name": name, "version": version, "architecture": arch,
                         "classification": "candidate_for_exact_payload_validation",
                         "payload_equivalence_verified": False,
                         "current_signed_source_matches": [{**row, "source": "termux-main",
                           "source_key_fingerprint": "A" * 40}]})
        source_rows.append(row)
    inventory = {"architecture": "x86_64", "packages": packages}
    indexes = {"source_results": [{"source": "termux-main", "state": "verified",
                 "key_fingerprint": "A" * 40, "inrelease_sha256": "b" * 64,
                 "index_sha256": "c" * 64, "index_size": 1000,
                 "packages": source_rows}]}
    return inventory, indexes


class BatchPreparationTests(unittest.TestCase):
    def test_selects_all_seven_exact_current_guest_identities_without_writes(self):
        inventory, indexes = fixture()
        result = MODULE.prepare(inventory, indexes)
        self.assertEqual(result["candidate_count"], 7)
        self.assertEqual(result["held_count"], 0)
        self.assertFalse(result["payload_equivalence_verified"])
        self.assertFalse(result["writes_performed"])

    def test_source_identity_drift_is_held_not_assumed(self):
        inventory, indexes = fixture()
        indexes["source_results"][0]["packages"][0]["sha256"] = "d" * 64
        result = MODULE.prepare(inventory, indexes)
        self.assertEqual(result["candidate_count"], 6)
        self.assertEqual(result["holds"][0]["name"], sorted(MODULE.REMAINING_NAMES)[0])

    def test_ambiguous_signed_rows_are_held(self):
        inventory, indexes = fixture()
        indexes["source_results"].append(dict(indexes["source_results"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate or empty verified source"):
            MODULE.prepare(inventory, indexes)

    def test_premature_equivalence_claim_fails_closed(self):
        inventory, indexes = fixture()
        inventory["packages"][0]["payload_equivalence_verified"] = True
        with self.assertRaisesRegex(ValueError, "prematurely claims"):
            MODULE.prepare(inventory, indexes)

    def test_non_x86_inventory_is_rejected(self):
        inventory, indexes = fixture()
        inventory["architecture"] = "aarch64"
        with self.assertRaisesRegex(ValueError, "not x86_64"):
            MODULE.prepare(inventory, indexes)


if __name__ == "__main__":
    unittest.main()

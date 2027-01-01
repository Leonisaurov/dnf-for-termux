import unittest

from scripts.verify_apt_stage_job_results import verify


class VerifyStageJobResultsTests(unittest.TestCase):
    def setUp(self):
        self.ddns = {
            "batch_id": "batch-ddns", "error_type": "CanaryError",
            "error": "download failed for https://tur.kcubeterm.com/pool/tur/ddns-go_7.0.8_aarch64.deb: HTTP Error 404: Not Found",
            "packages": [{"source": "termux-tur", "name": "ddns-go", "version": "7.0.8",
                          "architecture": "aarch64", "sha256": "a" * 64}],
        }
        self.allowed = {("termux-tur", "ddns-go", "7.0.8", "aarch64", "a" * 64, self.ddns["error"])}

    def report(self, failures):
        return {"job_id": "job-0002", "batch_count": 73,
                "completed_batch_count": 73 - len(failures),
                "failed_batch_count": len(failures), "failed_batches": failures}

    def test_all_successes_pass(self):
        result = verify(self.report([]), self.allowed)
        self.assertEqual(result["converted_batches"], 73)
        self.assertEqual(result["held_source_404_batches"], 0)

    def test_exact_signed_identity_404_is_held_and_accounted(self):
        result = verify(self.report([self.ddns]), self.allowed)
        self.assertEqual(result["converted_batches"], 72)
        self.assertEqual(result["held"][0]["deb_sha256"], "a" * 64)

    def test_unknown_identity_is_rejected(self):
        failure = {**self.ddns, "packages": [{**self.ddns["packages"][0], "name": "other"}]}
        with self.assertRaisesRegex(ValueError, "unapproved failed batch"):
            verify(self.report([failure]), self.allowed)

    def test_same_identity_non_404_is_rejected(self):
        failure = {**self.ddns, "error": self.ddns["error"].replace("404", "403")}
        with self.assertRaises(ValueError):
            verify(self.report([failure]), self.allowed)

    def test_incomplete_accounting_is_rejected(self):
        report = self.report([])
        report["completed_batch_count"] = 72
        with self.assertRaisesRegex(ValueError, "do not account"):
            verify(report, self.allowed)


if __name__ == "__main__":
    unittest.main()

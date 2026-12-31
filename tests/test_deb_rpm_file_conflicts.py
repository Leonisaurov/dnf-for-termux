import importlib.machinery
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = importlib.machinery.SourceFileLoader(
    "deb_rpm_file_conflicts", str(ROOT / "scripts/check-deb-rpm-file-conflicts.py")
).load_module()


class DebRpmFileConflictTests(unittest.TestCase):
    def make_deb(self, root: Path, payload_path: str) -> Path:
        package_root = root / "pkg"
        control = package_root / "DEBIAN"
        control.mkdir(parents=True)
        control.chmod(0o755)
        (control / "control").write_text(
            "Package: fixture-deb\nVersion: 1.0-1\nArchitecture: all\n"
            "Maintainer: fixture <fixture@example.invalid>\nDescription: fixture\n"
        )
        payload = package_root / payload_path.lstrip("/")
        payload.parent.mkdir(parents=True)
        payload.write_text("fixture\n")
        deb = root / "fixture.deb"
        subprocess.run(["dpkg-deb", "--build", str(package_root), str(deb)], check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return deb

    def test_rejects_deb_path_already_in_rpm_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            deb = self.make_deb(root, "/data/data/com.termux/files/usr/bin/yt-dlp")
            rpm_files = root / "rpm-files.txt"
            rpm_files.write_text("/data/data/com.termux/files/usr/bin/yt-dlp\n")
            self.assertEqual(CHECK.check(deb, rpm_files),
                             ["/data/data/com.termux/files/usr/bin/yt-dlp"])

    def test_allows_separate_dpkg_owned_python_module_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            deb = self.make_deb(
                root, "/data/data/com.termux/files/usr/lib/python3.14/site-packages/mixed_fixture.py"
            )
            rpm_files = root / "rpm-files.txt"
            rpm_files.write_text("/data/data/com.termux/files/usr/bin/yt-dlp\n")
            self.assertEqual(CHECK.check(deb, rpm_files), [])


if __name__ == "__main__":
    unittest.main()

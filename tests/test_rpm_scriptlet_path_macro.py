import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "packages/rpm/build.sh"


class RpmScriptletPathMacroTest(unittest.TestCase):
    def test_staged_rpm_package_installs_prefix_scriptlet_path_macro(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    'source "$1"; TERMUX_PKG_MASSAGEDIR="$2"; '
                    'TERMUX_PREFIX=/data/data/com.termux/files/usr; '
                    'termux_step_post_make_install',
                    "test-rpm-macro",
                    str(BUILD),
                    str(root),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.stdout, "")
            macro = root / "data/data/com.termux/files/usr/lib/rpm/macros.d/macros.termux-scriptlet-path"
            self.assertEqual(
                macro.read_text(),
                "%_install_script_path /data/data/com.termux/files/usr/bin:/sbin:/bin:/usr/sbin:/usr/bin:/usr/X11R6/bin\n",
            )


if __name__ == "__main__":
    unittest.main()

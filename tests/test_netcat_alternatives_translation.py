import importlib.machinery
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONVERTER = importlib.machinery.SourceFileLoader(
    "netcat_alternatives_converter", str(ROOT / "scripts/termux-apt-to-rpm.py")
).load_module()


POSTINST = f'''#!/data/data/com.termux/files/usr/bin/sh
if [ "$1" = 'configure' ]; then
  if [ -x "{CONVERTER.TERMUX_PREFIX}/bin/update-alternatives" ]; then
    update-alternatives \\
      --install "{CONVERTER.TERMUX_PREFIX}/bin/nc" "nc" "{CONVERTER.TERMUX_PREFIX}/bin/netcat-openbsd" 50 \\
      --slave "{CONVERTER.TERMUX_PREFIX}/bin/ncat" "ncat" "{CONVERTER.TERMUX_PREFIX}/bin/netcat-openbsd"
  fi
fi
'''

PRERM = f'''#!/data/data/com.termux/files/usr/bin/sh
if [ "$1" = 'remove' ]; then
  if [ -x "{CONVERTER.TERMUX_PREFIX}/bin/update-alternatives" ]; then
    update-alternatives --remove "nc" "{CONVERTER.TERMUX_PREFIX}/bin/netcat-openbsd"
  fi
fi
'''


class NetcatAlternativesTranslationTests(unittest.TestCase):
    def parts(self, filename: str, body: str):
        with tempfile.TemporaryDirectory() as temporary:
            control = Path(temporary)
            (control / filename).write_text(body)
            return CONVERTER.scriptlet_parts("netcat-openbsd", control, filename)

    def test_postinst_uses_the_checked_absolute_provider(self):
        interpreter, body = self.parts("postinst", POSTINST)
        self.assertEqual(interpreter, "/system/bin/sh")
        self.assertIn(f'"{CONVERTER.TERMUX_PREFIX}/bin/update-alternatives" \\', body)
        self.assertNotIn("    update-alternatives \\", body)

    def test_prerm_uses_the_checked_absolute_provider(self):
        _, body = self.parts("prerm", PRERM)
        self.assertIn(
            f'"{CONVERTER.TERMUX_PREFIX}/bin/update-alternatives" --remove', body
        )

    def test_unrecognized_upstream_shape_fails_closed(self):
        changed = POSTINST.replace("    update-alternatives \\", "    termux-alt \\")
        with self.assertRaisesRegex(CONVERTER.ConversionError, "known Termux netcat alternatives"):
            self.parts("postinst", changed)


if __name__ == "__main__":
    unittest.main()

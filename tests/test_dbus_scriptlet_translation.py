from __future__ import annotations

import importlib.machinery
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONVERTER = importlib.machinery.SourceFileLoader(
    "termux_apt_to_rpm_dbus_scriptlet_test",
    str(ROOT / "scripts" / "termux-apt-to-rpm.py"),
).load_module()


class DbusScriptletTranslationTests(unittest.TestCase):
    def write_postinst(self, body: str) -> tuple[tempfile.TemporaryDirectory, Path]:
        temporary = tempfile.TemporaryDirectory()
        control = Path(temporary.name)
        (control / "postinst").write_text("#!/data/data/com.termux/files/usr/bin/sh\n" + body)
        return temporary, control

    def test_generated_dbus_postinst_uses_prefix_absolute_uuidgen(self) -> None:
        temporary, control = self.write_postinst(
            "if [ ! -e /data/data/com.termux/files/usr/var/lib/dbus/machine-id ]; then\n"
            "mkdir -p /data/data/com.termux/files/usr/var/lib/dbus\n"
            "dbus-uuidgen > /data/data/com.termux/files/usr/var/lib/dbus/machine-id\n"
            "fi\nexit 0\n"
        )
        with temporary:
            interpreter, body = CONVERTER.scriptlet_parts("dbus", control, "postinst")
        self.assertEqual(interpreter, "/system/bin/sh")
        self.assertIn(
            '"/data/data/com.termux/files/usr/bin/dbus-uuidgen" > '
            '"/data/data/com.termux/files/usr/var/lib/dbus/machine-id"',
            body,
        )
        self.assertNotIn("\ndbus-uuidgen >", body)

    def test_changed_dbus_postinst_fails_closed(self) -> None:
        temporary, control = self.write_postinst(
            "dbus-uuidgen --ensure=/data/data/com.termux/files/usr/var/lib/dbus/machine-id\n"
        )
        with temporary, self.assertRaises(CONVERTER.ConversionError):
            CONVERTER.scriptlet_parts("dbus", control, "postinst")


if __name__ == "__main__":
    unittest.main()

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PARSER = ROOT / "scripts" / "mkrepo-entry-from-dep.sh"


class MkRepoRichDependencyTests(unittest.TestCase):
    def entry(self, value):
        prelude = r'''set -euo pipefail
xml_esc() { printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g; s/"/\&quot;/g; s/'"'"'/\&apos;/g'; }
parse_evr() {
  local evr="$1" epoch="0" ver rel=""
  if [[ "$evr" == *:* ]]; then epoch="${evr%%:*}"; evr="${evr#*:}"; fi
  if [[ "$evr" == *-* ]]; then ver="${evr%-*}"; rel="${evr##*-}"; else ver="$evr"; fi
  printf '%s|%s|%s' "$epoch" "$ver" "$rel"
}
'''
        script = f"{prelude}\nsource {PARSER}\nentry_from_dep \"$1\"\n"
        result = subprocess.run(
            ["bash", "-c", script, "test-entry", value],
            check=True,
            text=True,
            capture_output=True,
        )
        return result.stdout

    def test_rich_or_requirement_is_preserved(self):
        self.assertEqual(
            self.entry("(vulkan-loader-generic or vulkan-loader-android)"),
            '      <rpm:entry name="(vulkan-loader-generic or vulkan-loader-android)"/>\n',
        )

    def test_nested_rich_and_if_requirement_is_preserved(self):
        self.assertEqual(
            self.entry("((foo >= 2:1.4-3 and bar < 4) if baz)"),
            '      <rpm:entry name="((foo &gt;= 2:1.4-3 and bar &lt; 4) if baz)"/>\n',
        )

    def test_rich_expression_escapes_xml_metacharacters(self):
        self.assertEqual(
            self.entry("(foo&bar or baz)"),
            '      <rpm:entry name="(foo&amp;bar or baz)"/>\n',
        )

    def test_versioned_simple_requirement_keeps_flags_and_evr(self):
        self.assertEqual(
            self.entry("rpmlib(RichDependencies) <= 4.12.0-1"),
            '      <rpm:entry name="rpmlib(RichDependencies)" flags="LE" epoch="0" ver="4.12.0" rel="1"/>\n',
        )

    def test_versioned_arch_capability_remains_simple(self):
        self.assertEqual(
            self.entry("vulkan-loader-generic(x86-64) = 1.4.372-0"),
            '      <rpm:entry name="vulkan-loader-generic(x86-64)" flags="EQ" epoch="0" ver="1.4.372" rel="0"/>\n',
        )


if __name__ == "__main__":
    unittest.main()

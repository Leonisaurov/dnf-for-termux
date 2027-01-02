import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).parents[1] / 'scripts' / 'dnf5_plan_gate.py'
spec = importlib.util.spec_from_file_location('dnf5_plan_gate', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

POSITIVE = '''Package  Arch    Version     Repository
Installing:
 edbrowse aarch64 0:3.8.19-1 arm64-next-termux-main 1 MiB
\nTransaction Summary:
 Installing:         1 package
\nOperation aborted by the user.
'''


class Dnf5PlanGateTests(unittest.TestCase):
    def test_exact_install_only_plan_is_accepted(self):
        self.assertTrue(module.classify_plan(POSITIVE, 1, package='edbrowse', arch='aarch64').accepted)

    def test_missing_dependency_is_rejected(self):
        output = 'Failed to resolve the transaction:\n  - nothing provides quickjs-ng needed by edbrowse\n'
        self.assertFalse(module.classify_plan(output, 1, package='edbrowse', arch='aarch64').accepted)

    def test_removal_or_obsoletes_is_rejected(self):
        output = POSITIVE.replace(' Installing:         1 package',
                                  ' Removing:           1 package\n Installing:         1 package')
        self.assertFalse(module.classify_plan(output, 1, package='edbrowse', arch='aarch64').accepted)

    def test_ambiguous_output_is_rejected(self):
        self.assertFalse(module.classify_plan('Operation aborted by the user.', 1,
                                              package='edbrowse', arch='aarch64').accepted)

    def test_wrong_or_duplicate_package_row_is_rejected(self):
        output = POSITIVE.replace('edbrowse aarch64', 'other aarch64')
        self.assertFalse(module.classify_plan(output, 1, package='edbrowse', arch='aarch64').accepted)


if __name__ == '__main__':
    unittest.main()

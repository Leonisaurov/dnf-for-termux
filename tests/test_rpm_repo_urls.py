import unittest

from scripts.rpm_repo_paths import RepoPathError, resolve_repo_url


class RepoURLTests(unittest.TestCase):
    def test_relative_metadata_stays_on_pages_origin(self):
        self.assertEqual(
            resolve_repo_url("https://leonisaurov.github.io/dnf-for-termux/rpm/", "repodata/repomd.xml"),
            "https://leonisaurov.github.io/dnf-for-termux/rpm/repodata/repomd.xml",
        )

    def test_absolute_project_release_is_allowed(self):
        url = "https://github.com/Leonisaurov/dnf-for-termux/releases/download/v1/pkg-demo.rpm"
        self.assertEqual(resolve_repo_url("https://leonisaurov.github.io/dnf-for-termux/rpm/", url), url)

    def test_rejects_untrusted_or_unsafe_urls(self):
        base = "https://leonisaurov.github.io/dnf-for-termux/rpm/"
        for href in (
            "http://leonisaurov.github.io/dnf-for-termux/rpm/pkg.rpm",
            "https://evil.example/pkg.rpm",
            "https://user@github.com/Leonisaurov/dnf-for-termux/releases/download/v1/pkg.rpm",
            "https://github.com/Other/repo/releases/download/v1/pkg.rpm",
            "https://github.com/Leonisaurov/dnf-for-termux/releases/download/../../evil",
            "//evil.example/pkg.rpm",
            "../outside.rpm",
        ):
            with self.subTest(href=href), self.assertRaises(RepoPathError):
                resolve_repo_url(base, href)

    def test_rejects_untrusted_base(self):
        for base in (
            "http://leonisaurov.github.io/dnf-for-termux/rpm/",
            "https://evil.example/dnf-for-termux/rpm/",
            "https://leonisaurov.github.io/other/",
        ):
            with self.subTest(base=base), self.assertRaises(RepoPathError):
                resolve_repo_url(base, "repodata/repomd.xml")


if __name__ == "__main__":
    unittest.main()

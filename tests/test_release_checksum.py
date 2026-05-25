"""Tests for release archive line ending normalization and checksum reproducibility."""

import hashlib
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


class TestLineEndingNormalization(unittest.TestCase):
    """Verify that text files in release archives use LF line endings."""

    def _create_test_archive(self, tmpdir, with_crlf=False):
        """Build a small tar.gz archive with text files for testing."""
        src = os.path.join(tmpdir, "pkg-1.0")
        os.makedirs(src)
        content = "hello\nworld\n" if not with_crlf else "hello\r\nworld\r\n"
        with open(os.path.join(src, "README.txt"), "w", newline="") as f:
            f.write(content)
        with open(os.path.join(src, "METADATA"), "w", newline="") as f:
            f.write("name: test\nversion: 1.0\n")
        archive_path = os.path.join(tmpdir, "pkg-1.0.tar.gz")
        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(src, arcname="pkg-1.0")
        return archive_path

    def test_crlf_files_get_normalized(self):
        """Archives with CRLF should be normalized to LF."""
        with tempfile.TemporaryDirectory() as tmpdir:
            dist = os.path.join(tmpdir, "dist")
            os.makedirs(dist)
            archive = self._create_test_archive(tmpdir, with_crlf=True)
            import shutil
            shutil.copy(archive, os.path.join(dist, "pkg-1.0.tar.gz"))

            result = subprocess.run(
                ["bash", "scripts/normalize-and-checksum.sh", dist],
                capture_output=True, text=True,
                cwd=Path(__file__).resolve().parent.parent,
            )
            self.assertEqual(result.returncode, 0, f"Script failed: {result.stderr}")

            with tarfile.open(os.path.join(dist, "pkg-1.0.tar.gz"), "r:gz") as tar:
                readme = tar.extractfile("pkg-1.0/README.txt").read()
                self.assertNotIn(b"\r\n", readme,
                                 "README.txt still contains CRLF after normalization")

    def test_lf_files_unchanged(self):
        """Archives already using LF should remain unchanged."""
        with tempfile.TemporaryDirectory() as tmpdir:
            dist = os.path.join(tmpdir, "dist")
            os.makedirs(dist)
            archive = self._create_test_archive(tmpdir, with_crlf=False)
            import shutil
            shutil.copy(archive, os.path.join(dist, "pkg-1.0.tar.gz"))

            result = subprocess.run(
                ["bash", "scripts/normalize-and-checksum.sh", dist],
                capture_output=True, text=True,
                cwd=Path(__file__).resolve().parent.parent,
            )
            self.assertEqual(result.returncode, 0, f"Script failed: {result.stderr}")

            with tarfile.open(os.path.join(dist, "pkg-1.0.tar.gz"), "r:gz") as tar:
                readme = tar.extractfile("pkg-1.0/README.txt").read()
                self.assertEqual(readme, b"hello\nworld\n")

    def test_checksum_file_generated(self):
        """Checksum file should be created in dist directory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            dist = os.path.join(tmpdir, "dist")
            os.makedirs(dist)
            archive = self._create_test_archive(tmpdir, with_crlf=False)
            import shutil
            shutil.copy(archive, os.path.join(dist, "pkg-1.0.tar.gz"))

            result = subprocess.run(
                ["bash", "scripts/normalize-and-checksum.sh", dist],
                capture_output=True, text=True,
                cwd=Path(__file__).resolve().parent.parent,
            )
            self.assertEqual(result.returncode, 0, f"Script failed: {result.stderr}")

            checksum_path = os.path.join(dist, "checksums.sha256")
            self.assertTrue(os.path.exists(checksum_path),
                            "checksums.sha256 was not created")

            with open(checksum_path) as f:
                lines = f.readlines()
            self.assertTrue(len(lines) > 0, "Checksum file is empty")
            for line in lines:
                parts = line.strip().split()
                self.assertEqual(len(parts), 2,
                                 f"Malformed checksum line: {line.strip()}")

    def test_checksum_stability(self):
        """Running normalization twice produces identical archive checksums."""
        with tempfile.TemporaryDirectory() as tmpdir:
            dist1 = os.path.join(tmpdir, "dist1")
            dist2 = os.path.join(tmpdir, "dist2")
            os.makedirs(dist1)
            os.makedirs(dist2)

            archive = self._create_test_archive(tmpdir, with_crlf=True)
            import shutil
            shutil.copy(archive, os.path.join(dist1, "pkg-1.0.tar.gz"))
            shutil.copy(archive, os.path.join(dist2, "pkg-1.0.tar.gz"))

            cwd = str(Path(__file__).resolve().parent.parent)
            subprocess.run(
                ["bash", "scripts/normalize-and-checksum.sh", dist1],
                capture_output=True, text=True, cwd=cwd, check=True,
            )
            subprocess.run(
                ["bash", "scripts/normalize-and-checksum.sh", dist2],
                capture_output=True, text=True, cwd=cwd, check=True,
            )

            # Compare only the hash portion (paths will differ across tmp dirs)
            with open(os.path.join(dist1, "checksums.sha256")) as f:
                hash1 = f.read().strip().split()[0]
            with open(os.path.join(dist2, "checksums.sha256")) as f:
                hash2 = f.read().strip().split()[0]

            self.assertEqual(hash1, hash2,
                             "Archive checksums differ between two runs on same input")

    def test_gitattributes_exists_and_declares_lf(self):
        """Project must have .gitattributes declaring LF policy."""
        ga_path = Path(__file__).resolve().parent.parent / ".gitattributes"
        self.assertTrue(ga_path.exists(), ".gitattributes is missing")
        content = ga_path.read_text()
        self.assertIn("eol=lf", content,
                       ".gitattributes does not declare eol=lf policy")
        self.assertIn("text=auto", content,
                       ".gitattributes does not declare text=auto")


if __name__ == "__main__":
    unittest.main()

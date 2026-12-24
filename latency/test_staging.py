"""Check node isolation without downloading or running OpenSearch."""
from pathlib import Path
import tarfile
import tempfile
import unittest
from zipfile import ZipFile

from backports import branch_servers
from local import copy_node, sha256, unpack


class StagingTest(unittest.TestCase):
    def test_branch_builds_use_staged_stock_and_check_class_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            dist = base / "opensearch-2.19.9-SNAPSHOT"
            (dist / "lib").mkdir(parents=True)
            stock = dist / "lib" / (dist.name + ".jar")
            coord, data = base / "coord.jar", base / "data.jar"
            for jar in (stock, coord, data):
                with ZipFile(jar, "w") as z:
                    z.writestr("org/opensearch/action/search/TransportSearchScrollAction.class",
                               b"fix" if jar == coord else b"stock")
                    for name in ("action/search/SearchTransportService", "search/SearchService"):
                        z.writestr(f"org/opensearch/{name}.class", b"fix" if jar == data else b"stock")
            archive = base / "branch.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(dist, arcname=dist.name)
            staged = unpack(archive, base)
            servers = branch_servers(base, staged, archive, coord, data)
            self.assertEqual(servers["stock"], (None, sha256(stock)))
            with self.assertRaisesRegex(RuntimeError, "Unexpected changed classes"):
                branch_servers(base, staged, archive, data, coord)

    def test_only_jdk_is_shared(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "opensearch-fixture"
            for name in ("lib/server.jar", "config/opensearch.yml", "jdk/bin/java", "modules/jdk/file"):
                path = source / name
                path.parent.mkdir(parents=True)
                path.write_bytes(b"stock")
            (source / "jdk/bin/java").chmod(0o755)
            archive = base / "fixture.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(source, arcname=source.name)

            dist = unpack(archive, base)
            archive.unlink()  # Future nodes must not need the archive.
            coord = copy_node(dist, base / "coord")
            (coord / "lib/server.jar").write_bytes(b"patched")
            (coord / "config/opensearch.yml").write_bytes(b"private")
            (coord / "data").mkdir()
            self.assertFalse((coord / "jdk").exists())
            self.assertTrue((dist / "jdk/bin/java").stat().st_mode & 0o100)
            self.assertTrue((coord / "modules/jdk/file").is_file())
            for tree in (dist, copy_node(dist, base / "data")):
                self.assertEqual((tree / "lib/server.jar").read_bytes(), b"stock")
                self.assertEqual((tree / "config/opensearch.yml").read_bytes(), b"stock")
                self.assertFalse((tree / "data").exists())

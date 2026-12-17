import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from moodle_mcp import cache, downloads, reader
from samples import make_pdf

TOKEN = "private-token"
BASE = "https://moodle.example/webservice/pluginfile.php/42/mod_resource/content/1/"


def response(body: bytes, content_type="application/octet-stream"):
    rsp = Mock(status_code=200, headers={"Content-Type": content_type})
    rsp.iter_content.return_value = [body[:5], body[5:]]
    rsp.__enter__ = Mock(return_value=rsp)
    rsp.__exit__ = Mock(return_value=False)
    return rsp


def meta(name="notes.txt", size=0, moduleid=7, modified=100):
    return {"moduleid": moduleid, "module": "Material", "section": "Week 1",
            "filename": name, "filepath": "/", "filesize": size,
            "mimetype": "", "timemodified": modified}


class CacheCase(unittest.TestCase):
    max_mb = "1"

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        values = {cache.CACHE_DIR_ENV: self.directory.name, cache.CACHE_MAX_ENV: self.max_mb}
        for target, name, value in [
                (cache, "getenv", lambda key, default=None: values.get(key, default)),
                (downloads, "MOODLE_URL", "https://moodle.example/webservice/rest/server.php"),
                (downloads, "MOODLE_TOKEN", TOKEN)]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.root = Path(self.directory.name) / "files"

    def get(self, metadata, body, url=None):
        url = url or BASE + metadata["filename"] + "?forcedownload=1"
        with patch.object(downloads.requests, "get", return_value=response(body)) as get:
            cached = cache.get_file(metadata, url)
        return cached, get

    def cache_text(self):
        return "".join(p.read_text(encoding="latin-1") for p in self.root.iterdir()) + \
            " ".join(p.name for p in self.root.iterdir())


class CacheTests(CacheCase):
    def test_miss_then_verified_hit(self):
        cached, get = self.get(meta(size=5), b"hello")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(cached.path.read_bytes(), b"hello")
        again, get = self.get(meta(size=5), b"other")
        get.assert_not_called()
        self.assertEqual(again.sha256, cached.sha256)

    def test_corrupted_entry_is_downloaded_again(self):
        cached, _ = self.get(meta(), b"hello")
        cached.path.write_bytes(b"HELLO")  # same size, different hash
        again, get = self.get(meta(), b"hello")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(again.path.read_bytes(), b"hello")

    def test_missing_blob_is_downloaded_again(self):
        cached, _ = self.get(meta(), b"hello")
        cached.path.unlink()
        _, get = self.get(meta(), b"hello")
        self.assertEqual(get.call_count, 1)

    def test_new_version_on_moodle_changes_key(self):
        first, _ = self.get(meta(modified=100), b"v1")
        second, get = self.get(meta(modified=200), b"v2")
        self.assertEqual(get.call_count, 1)
        self.assertNotEqual(first.key, second.key)
        self.assertEqual(second.path.read_bytes(), b"v2")

    def test_key_and_files_never_contain_token(self):
        url = BASE + "notes.txt?forcedownload=1&token=" + TOKEN
        self.assertEqual(cache.cache_key(meta(), url),
                         cache.cache_key(meta(), BASE + "notes.txt?forcedownload=1"))
        self.get(meta(), b"hello", url=url)
        self.assertNotIn(TOKEN, self.cache_text())

    def test_failed_download_leaves_nothing(self):
        with patch.object(downloads.requests, "get",
                          return_value=response(b"<html>login</html>", "text/html")):
            with self.assertRaises(RuntimeError):
                cache.get_file(meta(), BASE + "notes.txt")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_file_larger_than_cache_is_refused_before_download(self):
        with patch.object(downloads.requests, "get") as get, \
                self.assertRaisesRegex(ValueError, "cache size limit"):
            cache.get_file(meta(size=2 * 1024 * 1024), BASE + "big.bin")
        get.assert_not_called()

    def test_invalid_limit(self):
        with patch.object(cache, "getenv", return_value="lots"), self.assertRaises(ValueError):
            cache.max_bytes()

    def test_derived_data_is_verified(self):
        cached, _ = self.get(meta(), b"hello")
        cache.write_derived(cached.key, "text.json", b'{"a": 1}')
        self.assertEqual(cache.read_derived(cached.key, "text.json"), b'{"a": 1}')
        (self.root / (cached.key + ".text.json")).write_bytes(b'{"a": 2}')
        self.assertIsNone(cache.read_derived(cached.key, "text.json"))

    def test_lru_eviction(self):
        chunk = b"x" * (400 * 1024)
        old, _ = self.get(meta("a.bin", moduleid=1), chunk)
        recent, _ = self.get(meta("b.bin", moduleid=2), chunk)
        past = time.time() - 1000
        os.utime(self.root / (old.key + ".json"), (past, past))
        self.get(meta("a.bin", moduleid=1), chunk)  # hit: "a" becomes most recent
        newest, _ = self.get(meta("c.bin", moduleid=3), chunk)  # 1.2 MiB > 1 MiB limit
        names = {p.name.split(".", 1)[0] for p in self.root.iterdir()}
        self.assertEqual(names, {old.key, newest.key})
        self.assertNotIn(recent.key, names)

    def test_stale_temporary_files_are_removed(self):
        self.root.mkdir(parents=True)
        stale = self.root / ".moodle-crashed"
        stale.write_bytes(b"partial")
        past = time.time() - 7200
        os.utime(stale, (past, past))
        self.get(meta(), b"hello")
        cache.evict()
        self.assertFalse(stale.exists())


class ReadCourseFileTests(CacheCase):
    max_mb = "64"

    def call(self, function, files, body, **kwargs):
        with patch.object(downloads, "_files", side_effect=lambda courseid: iter(files)), \
                patch.object(downloads.requests, "get", return_value=response(body)) as get:
            return function(42, 7, **kwargs), get

    def test_pdf_text_cached_after_first_read(self):
        pdf = make_pdf(["Graphs and trees", "Dijkstra"])
        files = [(meta("lesson.pdf"), BASE + "lesson.pdf")]
        result, get = self.call(reader.read_course_file, files, pdf)
        self.assertEqual(get.call_count, 1)
        self.assertEqual((result["format"], result["total_pages"]), ("pdf", 2))
        self.assertIn("Dijkstra", result["text"])
        again, get = self.call(reader.read_course_file, files, pdf, pages="2")
        get.assert_not_called()
        self.assertIn("Dijkstra", again["text"])
        self.assertNotIn("Graphs", again["text"])
        self.assertNotIn(TOKEN, json.dumps(result) + self.cache_text())

    def test_source_code(self):
        files = [(meta("main.c"), BASE + "main.c")]
        result, _ = self.call(reader.read_course_file, files, b"int main(void) { return 0; }\n")
        self.assertEqual(result["format"], "text")
        self.assertIn("int main", result["text"])

    def test_ambiguous_file(self):
        files = [(meta("a.pdf"), BASE + "a.pdf"), (meta("b.pdf"), BASE + "b.pdf")]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.call(reader.read_course_file, files, b"")
        result, _ = self.call(reader.read_course_file, files, make_pdf(["bee"]), filename="b.pdf")
        self.assertIn("bee", result["text"])

    def test_view_page(self):
        files = [(meta("lesson.pdf"), BASE + "lesson.pdf")]
        (image, image_format, total, name), _ = self.call(
            reader.view_course_page, files, make_pdf(["one", "two"]), page=2)
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.assertEqual((image_format, total, name), ("png", 2, "lesson.pdf"))

    def test_view_page_rejects_non_pdf(self):
        files = [(meta("notes.txt"), BASE + "notes.txt")]
        with self.assertRaisesRegex(ValueError, "PDF files only"):
            self.call(reader.view_course_page, files, b"plain text")


if __name__ == "__main__":
    unittest.main()

# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#79: the app reads the application manifest out of whisper-server.exe to learn whether the
server takes its -m / -vm arguments as UTF-8 (activeCodePage), and the build checks the staged
exe the same way. These tests build tiny PE images (tests/pe_fixture.py).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_pe_resources
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import struct
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from whisperwriter import pe_resources  # noqa: E402
import pe_fixture  # noqa: E402


class Resources(unittest.TestCase):
    def test_the_manifest_comes_back_as_it_was_embedded(self):
        data = pe_fixture.pe_with_manifest(pe_fixture.UTF8_MANIFEST)
        self.assertEqual(pe_resources.manifests(data), [pe_fixture.UTF8_MANIFEST])

    def test_a_section_that_is_not_the_first_is_found(self):
        data = pe_fixture.pe_with_manifest(pe_fixture.UTF8_MANIFEST, extra_sections=2)
        self.assertEqual(pe_resources.manifests(data), [pe_fixture.UTF8_MANIFEST])

    def test_other_resource_types_are_not_manifests(self):
        data = pe_fixture.pe_with_resources([(14, b'icon group'), (pe_fixture.RT_MANIFEST, b'<a/>'), (3, b'icon')])
        self.assertEqual(pe_resources.manifests(data), ['<a/>'])
        self.assertEqual(pe_resources.resource_blobs(data, 14), [b'icon group'])

    def test_a_bom_is_dropped(self):
        data = pe_fixture.pe_with_resources([(pe_fixture.RT_MANIFEST, b'\xef\xbb\xbf<a/>')])
        self.assertEqual(pe_resources.manifests(data), ['<a/>'])

    def test_no_resources_means_no_manifests(self):
        data = bytearray(pe_fixture.pe_with_manifest('<a/>'))
        data[0x40 + 24 + 112 + 16:0x40 + 24 + 112 + 24] = bytes(8)    # resource directory entry zeroed
        self.assertEqual(pe_resources.manifests(bytes(data)), [])

    def test_not_a_pe_file_is_refused(self):
        for data in (b'PK' + bytes(100), b'', b'MZ' + bytes(200)):
            with self.subTest(data=data[:4]), self.assertRaises((ValueError, KeyError, IndexError, struct.error)):
                pe_resources.manifests(data)


class Utf8CodePage(unittest.TestCase):
    def test_the_shipped_manifest_declares_it(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisper-server.manifest'), encoding='utf-8') as f:
            self.assertTrue(pe_resources.manifest_utf8_code_page(f.read()))

    def test_declared_and_not_declared(self):
        self.assertTrue(pe_resources.manifest_utf8_code_page(pe_fixture.UTF8_MANIFEST))
        self.assertFalse(pe_resources.manifest_utf8_code_page(pe_fixture.PLAIN_MANIFEST))
        for other in ('<activeCodePage>Legacy</activeCodePage>', '<activeCodePage>UTF-16</activeCodePage>',
                      '<activeCodePage/>', ''):
            with self.subTest(other=other):
                self.assertFalse(pe_resources.manifest_utf8_code_page(f'<assembly>{other}</assembly>'))

    def test_case_prefixes_and_attributes_do_not_matter(self):
        for text in ('<activeCodePage>utf-8</activeCodePage>',
                     '<ws:activeCodePage xmlns:ws="x"> UTF-8 </ws:activeCodePage>',
                     '<activeCodePage a="b">UTF-8</activeCodePage >'):
            with self.subTest(text=text):
                self.assertTrue(pe_resources.manifest_utf8_code_page(f'<assembly>{text}</assembly>'))

    def test_a_commented_out_line_does_not_count(self):
        self.assertFalse(pe_resources.manifest_utf8_code_page(
            '<assembly><!-- <activeCodePage>UTF-8</activeCodePage> --></assembly>'))

    def test_the_comment_in_the_shipped_file_is_not_what_makes_it_pass(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisper-server.manifest'), encoding='utf-8') as f:
            text = f.read()
        self.assertFalse(pe_resources.manifest_utf8_code_page(text.replace('>UTF-8</active', '>Legacy</active')))

    def exe(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'whisper-server.exe')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def test_a_file_is_judged_by_its_embedded_manifest(self):
        self.assertTrue(pe_resources.declares_utf8_code_page(self.exe(pe_fixture.pe_with_manifest(pe_fixture.UTF8_MANIFEST))))
        self.assertFalse(pe_resources.declares_utf8_code_page(self.exe(pe_fixture.pe_with_manifest(pe_fixture.PLAIN_MANIFEST))))

    def test_a_file_that_cannot_be_read_is_not_relied_on(self):
        self.assertFalse(pe_resources.declares_utf8_code_page(self.exe(b'not an executable')))
        self.assertFalse(pe_resources.declares_utf8_code_page(self.exe(b'')))
        self.assertFalse(pe_resources.declares_utf8_code_page(os.path.join(tempfile.gettempdir(), 'no-such-server.exe')))


if __name__ == '__main__':
    unittest.main()

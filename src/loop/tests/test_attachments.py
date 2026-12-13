"""Files attached in her window (attachments.py): kept in uploads/, checked, and turned into what she reads."""
import base64
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import attachments  # noqa: E402

def make_pdf(text: str) -> bytes:
    """A one-page PDF with a line of text, written by hand (pypdf reads it; nothing needed to make it)."""
    stream = f"BT /F1 12 Tf 10 50 Td ({text}) Tj ET".encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 100] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def png(color=(200, 120, 60), size=(40, 30)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class TrayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "uploads"
        self.tray = attachments.Tray(self.folder)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, name, data: bytes):
        return self.tray.add_data(name, base64.b64encode(data).decode())

    def test_a_text_file_goes_in_with_its_name(self):
        chip = self.add("list.md", b"- eggs\n- milk\n")
        self.assertEqual((chip["kind"], chip["error"]), ("text", ""))
        block, chips = self.tray.compose([chip["id"]])
        self.assertTrue(block.startswith(attachments.ATTACHED_MARK))
        self.assertIn('--- File "list.md" ---\n- eggs\n- milk\n', block)
        self.assertEqual([c["name"] for c in chips], ["list.md"])
        self.assertIsNone(attachments.wants_look(block))

    def test_text_past_the_limit_is_cut_and_says_so(self):
        with mock.patch.object(attachments, "MAX_TEXT_CHARS", 30):
            a = self.add("a.txt", b"x" * 20)
            b = self.add("b.txt", b"y" * 50)
            c = self.add("c.txt", b"z" * 5)
            block, _ = self.tray.compose([a["id"], b["id"], c["id"]])
        self.assertIn("x" * 20, block)
        self.assertIn("y" * 10 + "\n[Cut here: only the first 10 of 50 characters fit.]", block)
        self.assertNotIn("y" * 11, block)
        self.assertIn('File "c.txt": too much text already attached', block)

    def test_a_pdf_gives_its_text(self):
        chip = self.add("list.pdf", make_pdf("Palmtree shopping list"))
        self.assertEqual(chip["kind"], "pdf")
        block, _ = self.tray.compose([chip["id"]])
        self.assertIn("Palmtree shopping list", block)

    def test_a_picture_is_looked_at_not_pasted_in(self):
        chip = self.add("beach.png", png())
        self.assertEqual(chip["kind"], "image")
        self.assertTrue(chip["thumb"].startswith("data:image/jpeg;base64,"))
        block, _ = self.tray.compose([chip["id"]])
        stored = next(self.folder.iterdir()).name
        self.assertIn(f'look_at_image(file="{stored}")', block)
        self.assertEqual(attachments.wants_look(block), "image")

    def test_your_screen_is_a_look_at_the_screen(self):
        block, _ = self.tray.compose([self.tray.add_screen()["id"]])
        self.assertIn("look_at_screen", block)
        self.assertEqual(attachments.wants_look(block), "screen")

    def test_binary_and_too_big_files_are_refused_with_a_reason(self):
        exe = self.add("tool.exe", b"MZ\x00\x00binary")
        self.assertEqual(exe["error"], "not a file she can read")
        with mock.patch.object(attachments, "MAX_BYTES", 10):
            big = self.add("big.txt", b"a" * 11)
        self.assertIn("not sent", big["error"])
        self.assertEqual(self.tray.compose([exe["id"], big["id"]]), ("", []))
        self.assertFalse(self.folder.exists() and any(self.folder.iterdir()))

    def test_names_cant_leave_the_folder(self):
        chip = self.add("..\\..\\evil.txt", b"hi")
        stored = list(self.folder.iterdir())
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].parent, self.folder)
        self.assertEqual(chip["name"], "evil.txt")
        self.assertTrue(stored[0].name.endswith("-evil.txt"))
        ## Also the page can't name a path: only the base name is ever used
        self.assertEqual(attachments.safe_name("../../a b<c>.txt"), "a b_c_.txt")

    def test_a_file_on_disk_is_copied_and_removing_deletes_the_copy(self):
        src = Path(self.tmp.name) / "notes.py"
        src.write_text("print('hi')\n", encoding="utf-8")
        chip = self.tray.add_file(str(src), project="shoplist: notes.py")
        block, _ = self.tray.compose([chip["id"]])
        self.assertIn('--- File "notes.py" (from their project shoplist: notes.py) ---', block)
        self.tray.remove(chip["id"])
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertTrue(src.exists())   ## Your own file is never touched

    def test_a_fresh_tray_deletes_last_sessions_files(self):
        self.add("old.txt", b"old")
        attachments.Tray(self.folder)                 ## Not fresh: kept
        self.assertTrue(any(self.folder.iterdir()))
        attachments.Tray(self.folder, fresh=True)
        self.assertFalse(self.folder.exists())

    def test_unknown_ids_send_nothing(self):
        self.assertEqual(self.tray.compose(["nope"]), ("", []))


if __name__ == "__main__":
    unittest.main()

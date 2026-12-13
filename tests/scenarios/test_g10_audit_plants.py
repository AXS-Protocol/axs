"""G10 and the audit column of section 11: black-box plants.  Each first shows the audit passes,
then damages one thing without knowing the store's schema, and requires the audit to fail.
"""

from __future__ import annotations

import os
import stat

from .harness import ScenarioCase


class BlackBoxPlants(ScenarioCase):
    def audit_passes(self, c, *flags):
        return self.check_audit_pass(self.ok(c.audit(*flags)))

    def audit_fails(self, c, *flags):
        failure = self.failure(c.audit(*flags), "audit_failed", status=3)
        self.assertEqual(failure["committed"], "no")
        return failure

    def make_writable(self, path):
        os.chmod(path, stat.S_IMODE(os.stat(path).st_mode) | stat.S_IWUSR)

    def replace_in_store(self, c, old: bytes, new: bytes) -> int:
        """Replace each ``old`` by ``new`` (same length) in the store file; return the count."""
        self.assertEqual(len(old), len(new))
        data = c.store.read_bytes()
        count = data.count(old)
        if count:
            c.store.write_bytes(data.replace(old, new))
        return count

    def test_flipped_byte_in_an_artifact_fails_the_artifact_audit(self):
        """Section 6.2 audit --artifacts re-hashes every artifact file; a changed byte fails it."""
        c = self.commons("a", "b")
        data = b"0123456789" * 100
        artifact = c.put_artifact("a", "data.bin", data)
        self.admit(c, "a", "b", refs=[artifact["sha256"]])
        self.audit_passes(c, "--artifacts")
        path = c.artifact_file(artifact["sha256"])
        self.assertEqual(path.read_bytes(), data)
        self.damage(c)
        self.make_writable(path)
        flipped = bytearray(data)
        flipped[500] ^= 0x01
        path.write_bytes(bytes(flipped))
        self.assertNotEqual(path.read_bytes(), data, "the plant landed")
        self.audit_fails(c, "--artifacts")

    def test_fetching_a_changed_artifact_fails_file_error_and_leaves_no_file(self):
        """Section 6.1 artifact get: a digest mismatch is the failure file_error, no file left."""
        c = self.commons("a", "b")
        data = b"fetch me\n" * 10
        artifact = c.put_artifact("a", "data.txt", data)
        path = c.artifact_file(artifact["sha256"])
        self.damage(c)
        self.make_writable(path)
        path.write_bytes(data.replace(b"fetch", b"fetcH", 1))
        reply = c.sym("b", "artifact", "get", artifact["sha256"])
        failure = self.failure(reply, "file_error", status=3)
        self.assertEqual(failure["committed"], "no")
        self.assertEqual(list(c.work("b", "incoming").iterdir()), [], "no file left in incoming")

    def test_deleted_artifact_file_that_a_record_cites_fails_the_artifact_audit(self):
        """Section 4.1 refs are stored; deleting the cited file fails audit --artifacts."""
        c = self.commons("a", "b")
        artifact = c.put_artifact("a", "cited.txt", b"cited bytes\n")
        self.admit(c, "a", "b", refs=[artifact["sha256"]])
        self.audit_passes(c, "--artifacts")
        path = c.artifact_file(artifact["sha256"])
        self.damage(c)
        path.unlink()
        self.assertFalse(path.exists(), "the plant landed")
        self.audit_fails(c, "--artifacts")

    def test_changed_record_body_in_the_store_fails_the_audit(self):
        """G2, section 6.2: the audit recomputes every fingerprint from the stored bytes."""
        c = self.commons("a", "b")
        marker = b"plantmarker7f3a9c41d2"
        self.admit(c, "a", "b", body="before " + marker.decode() + " after")
        self.audit_passes(c)
        self.damage(c)
        count = self.replace_in_store(c, marker, marker[:-1] + b"3")
        if not count:
            self.skipTest("the body's text is not stored as plain UTF-8 in commons.sqlite")
        self.audit_fails(c)

    def test_changed_head_hash_in_the_store_fails_the_audit(self):
        """G10, section 6.2: the audit checks the journal's hash chain."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        head = c.head()[1]
        self.audit_passes(c)
        self.damage(c)
        changed = "0" if head[-1] != "0" else "1"
        count = self.replace_in_store(
            c, head.encode("ascii"), (head[:-1] + changed).encode("ascii")
        )
        if not count:
            raw = bytes.fromhex(head)
            count = self.replace_in_store(c, raw, raw[:-1] + bytes([raw[-1] ^ 0x01]))
        if not count:
            self.skipTest("the head hash is stored neither as hex text nor as 32 raw bytes")
        reply = c.audit()
        # A changed hash may also make the store unreadable; either way the audit must not pass.
        self.assertNotEqual(
            reply.status, 0, "the audit passed a broken hash chain" + reply.describe()
        )
        self.failure(reply, status=3)

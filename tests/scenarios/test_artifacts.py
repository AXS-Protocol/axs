"""Artifacts (sections 6.1, 7, G11) and the file-name rule of section 3.3."""

from __future__ import annotations

import os
import stat

from .harness import ARTIFACT_MAX, ScenarioCase, sha256_hex

# Section 3.3: outside the pattern is invalid_argument; absent, a link or a folder unknown_file.
BAD_NAME = "invalid_argument"


class PutAndGet(ScenarioCase):
    def test_put_then_get_round_trip_with_digest(self):
        """Section 6.1: put stores the bytes under their SHA-256; get copies them to incoming."""
        c = self.commons("a", "b")
        data = bytes(range(256)) * 400
        c.put_outgoing("a", "blob.bin", data)
        obj = self.advanced(c, 1, lambda: self.ok(c.sym("a", "artifact", "put", "blob.bin")))
        self.check_artifact(obj["artifact"], data)
        self.assertIs(obj["duplicate"], False)
        stored = c.artifact_file(obj["artifact"]["sha256"])
        self.assertEqual(stored.read_bytes(), data, "section 3.2: artifacts/<sha256>")
        self.assertEqual(stat.S_IMODE(os.stat(stored).st_mode) & 0o222, 0, "section 3.2: read-only")
        self.assertEqual(c.status()["artifacts"], 1)

        got = self.unchanged(
            c, lambda: self.ok(c.sym("b", "artifact", "get", obj["artifact"]["sha256"]))
        )
        self.check_artifact(got["artifact"], data)
        target = c.work("b", "incoming") / obj["artifact"]["sha256"]
        self.check_path(got["file"], target)
        self.assertEqual(target.read_bytes(), data)
        self.assertEqual(sha256_hex(target.read_bytes()), obj["artifact"]["sha256"])

    def test_storing_the_same_bytes_again_is_a_duplicate(self):
        """Section 6.1 artifact put: the same bytes again, under any name, are a duplicate."""
        c = self.commons("a", "b")
        first = c.put_artifact("a", "one.txt", b"same bytes\n")
        c.put_outgoing("b", "two.txt", b"same bytes\n")
        obj = self.unchanged(c, lambda: self.ok(c.sym("b", "artifact", "put", "two.txt")))
        self.assertIs(obj["duplicate"], True)
        self.assertEqual(obj.get("name"), "two.txt")
        self.assertEqual(obj["artifact"], first)
        self.assertEqual(c.status()["artifacts"], 1)

    def test_any_participant_may_fetch_any_artifact(self):
        """Section 7: any participant of the commons may fetch any artifact, cited or not."""
        c = self.commons("a", "b", "c")
        artifact = c.put_artifact("a", "free.txt", b"for anyone\n")
        for name in ("a", "b", "c"):
            got = self.ok(c.sym(name, "artifact", "get", artifact["sha256"]))
            self.assertEqual(
                (c.work(name, "incoming") / artifact["sha256"]).read_bytes(), b"for anyone\n"
            )
            self.check_artifact(got["artifact"], b"for anyone\n")

    def test_get_of_an_unknown_digest_is_refused_unknown_artifact(self):
        """Section 6.1 artifact get: refused unknown_artifact."""
        c = self.commons("a", "b")
        self.refuse(c, "unknown_artifact", "a", "artifact", "get", sha256_hex(b"never stored"))

    def test_digest_from_another_commons_is_unknown_here(self):
        """Section 2 Commons: each commons has its own artifacts."""
        c = self.commons("a", "b")
        other = self.commons("a", "b", folder="other")
        foreign = other.put_artifact("a", "theirs.txt", b"stored elsewhere\n")
        self.refuse(c, "unknown_artifact", "a", "artifact", "get", foreign["sha256"])
        self.refuse_submit(c, "unknown_artifact", "a", "b", refs=[foreign["sha256"]])


class Files(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")
        self.outside = self.root / "outside.txt"
        self.outside.write_bytes(b"outside the commons\n")

    def put_refused(self, name, codes):
        self.refuse(self.c, codes, "a", "artifact", "put", name)
        self.assertEqual(self.c.status()["artifacts"], 0)

    def test_name_not_in_outgoing_is_refused_unknown_file(self):
        """Section 6.1 artifact put: unknown_file for a name with no file in outgoing."""
        self.put_refused("absent.txt", "unknown_file")

    def test_folder_in_outgoing_is_refused_unknown_file(self):
        """Section 3.3: the name must be a regular file."""
        (self.c.work("a", "outgoing") / "folder").mkdir()
        self.put_refused("folder", "unknown_file")

    def test_link_in_outgoing_is_not_followed(self):
        """Section 3.3: a name is opened without following links; a link to outside is refused."""
        link = self.c.work("a", "outgoing") / "link.txt"
        os.symlink(self.outside, link)
        self.put_refused("link.txt", "unknown_file")
        self.refuse_submit(self.c, "unknown_file", "a", "b", body_file="link.txt")
        inside = self.c.put_outgoing("a", "real.txt", b"inside\n")
        os.symlink(inside, self.c.work("a", "outgoing") / "inner-link.txt")
        self.put_refused("inner-link.txt", "unknown_file")

    def test_names_that_are_not_one_path_component_are_refused(self):
        """Section 3.3: a file name is one path component; no command takes a path."""
        sub = self.c.work("a", "outgoing") / "sub"
        sub.mkdir()
        (sub / "f.txt").write_bytes(b"in a sub-folder\n")
        (self.c.work("a", "incoming") / "f.txt").write_bytes(b"in incoming\n")
        for name in ("sub/f.txt", "../incoming/f.txt", "..", ".", str(self.outside)):
            with self.subTest(name=name):
                self.put_refused(name, BAD_NAME)
                self.refuse_submit(self.c, BAD_NAME, "a", "b", body_file=name)

    def test_names_outside_the_pattern_are_refused(self):
        """Section 3.3: names outside [A-Za-z0-9][A-Za-z0-9._-]{0,127} are invalid_argument."""
        names = [".hidden", "x" * 129, "_under", "space name", "café"]
        for name in names:
            self.c.put_outgoing("a", name, b"present but ill-named\n")
        for name in names:
            with self.subTest(name=name):
                self.put_refused(name, BAD_NAME)

    def test_longest_valid_name_is_accepted(self):
        """Section 3.3: 128 characters is within the pattern."""
        name = "A" + "b.c_d-" * 21 + "x"
        self.assertEqual(len(name), 128)
        self.c.put_outgoing("a", name, b"long name\n")
        self.check_artifact(self.c.put_artifact("a", name, b"long name\n"), b"long name\n")


class Limit(ScenarioCase):
    def test_8_mib_is_accepted_and_one_byte_more_is_refused(self):
        """G11, section 7: at most 8 MiB; one byte more is refused artifact_too_large."""
        c = self.commons("a", "b")
        big = os.urandom(1024) * (ARTIFACT_MAX // 1024)
        self.assertEqual(len(big), ARTIFACT_MAX)
        artifact = c.put_artifact("a", "exact.bin", big)
        self.check_artifact(artifact, big)
        os.unlink(c.work("a", "outgoing") / "exact.bin")
        c.put_outgoing("a", "over.bin", big + b"!")
        self.refuse(c, "artifact_too_large", "a", "artifact", "put", "over.bin")
        os.unlink(c.work("a", "outgoing") / "over.bin")
        self.assertFalse(c.artifact_file(sha256_hex(big + b"!")).exists())
        self.assertEqual(c.status()["artifacts"], 1)
        record = self.admit(c, "a", "b", refs=[artifact["sha256"]])
        self.assertEqual(
            c.read_record("b", record["id"])["record"]["refs"],
            [{"sha256": artifact["sha256"], "size": ARTIFACT_MAX}],
        )


class Refs(ScenarioCase):
    def test_ref_to_a_stored_artifact_carries_its_stored_size(self):
        """Section 6.1 submit: the size of each ref is filled in from the stored artifact."""
        c = self.commons("a", "b")
        data = b"plan line\n" * 321
        artifact = c.put_artifact("a", "plan.txt", data)
        record = self.admit(c, "a", "b", refs=[artifact["sha256"]])
        refs = c.read_record("b", record["id"])["record"]["refs"]
        self.assertEqual(refs, [{"sha256": artifact["sha256"], "size": len(data)}])
        item = self.present(c, "b")[0]
        self.assertEqual(item["record"]["refs"], refs)

    def test_ref_to_an_unknown_artifact_is_refused(self):
        """Section 7: a record is admitted only if every artifact it cites is stored."""
        c = self.commons("a", "b")
        known = c.put_artifact("a", "known.txt", b"known\n")
        self.refuse_submit(
            c, "unknown_artifact", "a", "b", refs=[known["sha256"], sha256_hex(b"unknown")]
        )
        self.assertEqual(c.status()["records"], 0)

    def test_artifact_stored_by_another_participant_may_be_cited(self):
        """Section 7: artifacts belong to the commons, not to the participant that stored them."""
        c = self.commons("a", "b")
        artifact = c.put_artifact("b", "theirs.txt", b"stored by b\n")
        self.admit(c, "a", "b", refs=[artifact["sha256"]])


class NamedRefs(ScenarioCase):
    def test_name_belongs_to_the_reference(self):
        c = self.commons("a", "b")
        c.put_outgoing("a", "report.md", b"report")
        put = self.ok(c.sym("a", "artifact", "put", "report.md"))
        digest = put["artifact"]["sha256"]
        self.assertEqual(put.get("ref"), f"{digest}:report.md")
        for name in ("report.md", "other.md", None):
            ref = digest if name is None else f"{digest}:{name}"
            record = self.admit(c, "a", "b", refs=[ref])
            expected = dict(put["artifact"])
            if name:
                expected["name"] = name
            self.assertEqual(c.read_record("b", record["id"])["record"]["refs"], [expected])
            args = ("artifact", "get", digest, "--from", record["label"])
            got = self.ok(c.sym("b", *args))
            target = c.work("b", "incoming") / (name or digest)
            self.check_path(got["file"], target)
            self.assertEqual(target.read_bytes(), b"report")
            self.assertEqual(self.ok(c.sym("b", *args)), got)
        items = self.check_worklist(c.worklist("b"), "b")
        self.assertEqual(
            [item["record"]["refs"][0].get("name") for item in items],
            ["report.md", "other.md", None],
        )
        self.assertEqual(self.ok(c.op("audit", "--artifacts"))["artifacts_rehashed"], 1)

    def test_bad_names_and_unrelated_records(self):
        c = self.commons("a", "b")
        digest = c.put_artifact("a", "one", b"bytes")["sha256"]
        for name in ("", "../outside", ".hidden", "x:y", "x" * 129):
            self.refuse_submit(c, "invalid_record", "a", "b", refs=[f"{digest}:{name}"])
        self.refuse_submit(c, "invalid_record", "a", "b", refs=[digest, f"{digest}:a"])
        other = self.admit(c, "a", "b")
        self.refuse(c, "unknown_record", "b", "artifact", "get", digest, "--from", "a-99")
        self.refuse(c, "invalid_argument", "b", "artifact", "get", digest, "--from", other["id"])
        self.assertEqual(list(c.work("b", "incoming").iterdir()), [])

    def test_named_fetch_never_replaces_another_file(self):
        c = self.commons("a", "b")
        digest = c.put_artifact("a", "one", b"new")["sha256"]
        row = self.admit(c, "a", "b", refs=[f"{digest}:plan.md"])
        args = ("artifact", "get", digest, "--from", row["id"])
        folder = c.work("b", "incoming")
        original = folder / "plan.md"
        original.write_bytes(b"old")
        alternate = folder / f"plan.{digest[:12]}.md"
        self.check_path(self.ok(c.sym("b", *args))["file"], alternate)
        self.assertEqual(alternate.read_bytes(), b"new")
        alternate.write_bytes(b"other")
        self.failure(c.sym("b", *args), "file_error")
        self.assertEqual(original.read_bytes(), b"old")
        self.assertEqual(alternate.read_bytes(), b"other")
        self.assertEqual(set(folder.iterdir()), {original, alternate})

    def test_digest_fetch_preserves_a_file_named_like_its_digest(self):
        c = self.commons("a", "b")
        first = c.put_artifact("a", "first", b"A")["sha256"]
        second = c.put_artifact("a", "second", b"B")["sha256"]
        row = self.admit(c, "a", "b", refs=[f"{first}:{second}"])
        self.ok(c.sym("b", "artifact", "get", first, "--from", row["id"]))
        folder = c.work("b", "incoming")
        failure = self.failure(c.sym("b", "artifact", "get", second), "file_error")
        self.assertEqual(failure["committed"], "no")
        self.assertEqual(list(folder.iterdir()), [folder / second])
        own = self.admit(c, "a", "b", refs=[f"{second}:{second}"])
        failure = self.failure(
            c.sym("b", "artifact", "get", second, "--from", own["label"]), "file_error"
        )
        self.assertEqual(failure["committed"], "no")
        self.assertEqual(list(folder.iterdir()), [folder / second])
        self.assertEqual((folder / second).read_bytes(), b"A")

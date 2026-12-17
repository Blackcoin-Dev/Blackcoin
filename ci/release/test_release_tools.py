#!/usr/bin/env python3
# Copyright (c) 2026 The Blackcoin developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.
"""Regression tests for fail-closed release metadata and identity tooling."""

import copy
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile


TOOLS = Path(__file__).resolve().parent
MIXED_VERSION_TOOLS = TOOLS.parent / "mixed-version"
SOURCE_SHA = "d161e279be86b3bc20a8c59d3e08e66cbacbeeaa"
FINGERPRINT = "SHA256:jAkpBudDw+ntWHSUx3e1KY+czAFjnlaPxQtRFtptL70"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reproducibility_report(package_label, channel, configured_version, artifacts):
    """A report with a digest entry for every file already in the artifact directory."""
    lines = [
        f"package_label={package_label}",
        f"prerelease_channel={channel}",
        f"configured_version={configured_version}",
        "target=linux-64-bit",
    ]
    for path in sorted(artifacts.iterdir()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  linux-64-bit/{path.name}")
    lines.append(f"source_commit={SOURCE_SHA}")
    return "\n".join(lines) + "\n"


def load_mixed_version_module(name):
    spec = importlib.util.spec_from_file_location(
        name, MIXED_VERSION_TOOLS / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseToolTests(unittest.TestCase):
    def test_manpage_generator_accepts_source_commit_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_commit = "0123456789abcdef0123456789abcdef01234567"
            reported_versions = {
                "src/blackcoind": "v30.1.5.2rc1-0123456789ab",
                "src/blackcoin-cli": f"v30.1.5.2rc1-g{source_commit}",
                "src/blackcoin-tx": "v30.1.5.2rc1-custom",
                "src/blackcoin-wallet": "v30.1.5.2rc1-0123456789ab-dirty",
                "src/blackcoin-util": "v30.1.5.2rc1",
                "src/qt/blackcoin-qt": "v30.1.5.2rc1-0123456789ab",
            }
            for relative, reported_version in reported_versions.items():
                binary = root / relative
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.write_text(
                    "#!/bin/sh\n"
                    f"printf '%s\\n' 'Blackcoin version {reported_version}' "
                    f"'Source commit: {source_commit}' "
                    "'Copyright (C) 2026 Blackcoin Developers'\n",
                    encoding="utf-8",
                )
                binary.chmod(0o755)

            help2man = root / "help2man"
            help2man.write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                "import subprocess\n"
                "import sys\n"
                "output = Path(sys.argv[sys.argv.index('-o') + 1])\n"
                "version = next(arg.split('=', 1)[1] for arg in sys.argv "
                "if arg.startswith('--version-string='))\n"
                "reported = subprocess.check_output([sys.argv[-1], '--version'], "
                "text=True).splitlines()[0].split()[-1]\n"
                "escaped_version = version.replace('-', chr(92) + '-')\n"
                "escaped_reported = reported.replace('-', chr(92) + '-')\n"
                "output.write_text('.TH BLACKCOIN 1 ' + escaped_version + "
                "'\\nBlackcoin version ' + escaped_reported + "
                "'\\nSource commit: 0123456789abcdef0123456789abcdef01234567\\n', "
                "encoding='utf-8')\n",
                encoding="utf-8",
            )
            help2man.chmod(0o755)
            mandir = root / "man"
            mandir.mkdir()
            environment = os.environ.copy()
            environment.update({
                "TOPDIR": str(root),
                "BUILDDIR": str(root),
                "MANDIR": str(mandir),
                "HELP2MAN": str(help2man),
            })
            script = TOOLS.parent.parent / "contrib/devtools/gen-manpages.py"
            result = subprocess.run(
                [sys.executable, str(script)],
                check=True,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertIn("WARNING: Binaries were built from a dirty tree.", result.stdout)
            generated = sorted(mandir.glob("*.1"))
            self.assertEqual(len(generated), 6)
            expected_versions = {
                "blackcoind.1": "v30.1.5.2rc1",
                "blackcoin-cli.1": "v30.1.5.2rc1",
                "blackcoin-tx.1": "v30.1.5.2rc1-custom",
                "blackcoin-wallet.1": "v30.1.5.2rc1-dirty",
                "blackcoin-util.1": "v30.1.5.2rc1",
                "blackcoin-qt.1": "v30.1.5.2rc1",
            }
            for manpage in generated:
                text = manpage.read_text(encoding="utf-8")
                self.assertNotIn("Source commit:", text)
                self.assertIn(expected_versions[manpage.name].replace('-', r'\-'), text)
                self.assertNotRegex(text, r"v30\.1\.5\.2rc1(?:\\-|-)(?:[0-9a-f]{12,40}|g[0-9a-f]{40})")

    def test_tracked_manpages_match_final_source_version(self):
        root = TOOLS.parent.parent
        configure = (root / "configure.ac").read_text(encoding="utf-8")
        components = []
        for name in ("MAJOR", "MINOR", "BUILD", "REVISION"):
            match = re.search(
                rf"^define\(_CLIENT_VERSION_{name}, ([0-9]+)\)$",
                configure,
                re.MULTILINE,
            )
            self.assertIsNotNone(match)
            components.append(match.group(1))
        self.assertEqual(components, ["30", "1", "7", "0"])
        # A zero maintenance revision is not part of the version string.
        version = ".".join(components[:3])
        self.assertEqual(version, "30.1.7")
        self.assertIn("define(_CLIENT_VERSION_RC, 0)", configure)
        self.assertIn("define(_CLIENT_VERSION_IS_RELEASE, true)", configure)

        manpages = sorted((root / "doc" / "man").glob("blackcoin*.1"))
        self.assertEqual(
            [path.name for path in manpages],
            [
                "blackcoin-cli.1",
                "blackcoin-qt.1",
                "blackcoin-tx.1",
                "blackcoin-util.1",
                "blackcoin-wallet.1",
                "blackcoind.1",
            ],
        )
        for manpage in manpages:
            with self.subTest(manpage=manpage.name):
                text = manpage.read_text(encoding="utf-8")
                header = next(line for line in text.splitlines() if line.startswith(".TH "))
                self.assertRegex(header, rf'"[^"\n]+ v{re.escape(version)}"(?:\s|$)')
                self.assertEqual(re.findall(r"\bv30[.]1[.]7rc[0-9]+\b", text), [])
                self.assertEqual(set(re.findall(r"\bv30[.]1[.]7[0-9A-Za-z.]*", text)), {f"v{version}"})
                self.assertNotIn(f"v{version}rc", text)
                self.assertNotIn("v30.1.5.1", text)
                self.assertNotIn("v30.1.4", text)
                self.assertNotIn("Source commit:", text)
                self.assertNotRegex(text, rf"{re.escape('v' + version)}(?:\\-|-)(?:[0-9a-f]{{12,40}}|g[0-9a-f]{{40}}|dirty)")

    def test_development_identity_rejects_invalid_candidate_modes(self):
        lint = load_path("lint_candidate_negative", TOOLS.parent.parent / "test" / "lint" / "lint-quantum-doc-invariants.py")
        template = (
            "define(_CLIENT_VERSION_MAJOR, 30)\n"
            "define(_CLIENT_VERSION_MINOR, 1)\n"
            "define(_CLIENT_VERSION_BUILD, 7)\n"
            "define(_CLIENT_VERSION_REVISION, {revision})\n"
            "define(_CLIENT_VERSION_RC, {rc})\n"
            "define(_CLIENT_VERSION_IS_RELEASE, {release})\n"
        )
        for revision, rc, release in ((0, 0, "false"), (0, 2, "true"), (1, 2, "false")):
            with self.subTest(revision=revision, rc=rc, release=release), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "configure.ac").write_text(template.format(revision=revision, rc=rc, release=release), encoding="utf-8")
                failures = []
                lint.check_release_identity(root, failures)
                self.assertEqual(len(failures), 1)
                self.assertIn("positive RC/false", failures[0])
        for rc in (1, 2, 3):
            with self.subTest(valid_rc=rc), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "configure.ac").write_text(template.format(revision=0, rc=rc, release="false"), encoding="utf-8")
                failures = []
                with mock.patch.object(lint, "check_development_release_identity") as development:
                    lint.check_release_identity(root, failures)
                self.assertEqual(failures, [])
                development.assert_called_once_with(root, failures)

    def test_tracked_manpages_reject_candidate_or_prefix_version(self):
        original_tools = TOOLS
        configure = (TOOLS.parent.parent / "configure.ac").read_text(encoding="utf-8")
        final_version = "30.1.7"
        # Execute the complete checker on a copy, then on copies whose header or
        # body names a candidate or a longer version that only starts the same.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "configure.ac").write_text(configure, encoding="utf-8")
            (root / "ci" / "release").mkdir(parents=True)
            (root / "doc" / "man").mkdir(parents=True)
            for source in (original_tools.parent.parent / "doc" / "man").glob("blackcoin*.1"):
                (root / "doc" / "man" / source.name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            with mock.patch.dict(globals(), {"TOOLS": root / "ci" / "release"}):
                self.test_tracked_manpages_match_final_source_version()
                cli = root / "doc" / "man" / "blackcoin-cli.1"
                correct = cli.read_text(encoding="utf-8")
                # A header naming another version fails in every case; a body does
                # when it names a candidate or a longer version of this line.
                for mismatch, placements in (
                    (f"{final_version}rc1", (True, False)),
                    (f"{final_version}0", (True, False)),
                    ("30.1.6", (True,)),
                ):
                    for header_only in placements:
                        lines = [line.replace(final_version, mismatch) if line.startswith(".TH ") == header_only else line
                                 for line in correct.splitlines(keepends=True)]
                        self.assertNotEqual("".join(lines), correct)
                        cli.write_text("".join(lines), encoding="utf-8")
                        with self.subTest(invalid_version=mismatch, header_only=header_only), \
                             mock.patch.object(self, "subTest", return_value=contextlib.nullcontext()):
                            with self.assertRaises(AssertionError):
                                self.test_tracked_manpages_match_final_source_version()
                cli.write_text(correct, encoding="utf-8")
                self.test_tracked_manpages_match_final_source_version()

    def test_final_release_requires_signed_source_and_exact_acknowledgement(self):
        workflow = (
            TOOLS.parent.parent / ".github/workflows/build.yml"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "UNSIGNED_FINAL_ACK: ${{ vars.UNSIGNED_FINAL_ACK }}",
            workflow,
        )
        self.assertIn('test "$BASE_VERSION" = "30.1.7"', workflow)
        self.assertIn("expected='V30.1.7'", workflow)
        self.assertIn("expected_ack='V30.1.7'", workflow)
        self.assertIn('NOTES="doc/release-notes/release-notes-$VERSION.md"', workflow)
        self.assertIn("Final release notes retain candidate or RC status", workflow)
        self.assertIn("unreleased[[:space:]]+candidate|30[.]1[.]7rc[0-9]+", workflow)
        self.assertIn("--require-signatures", workflow)
        self.assertIn(f"--signing-fingerprint '{FINGERPRINT}'", workflow)
        self.assertNotIn("--require-unsigned-objects", workflow)
        self.assertIn(
            'publish_verified_release.py',
            workflow,
        )
        self.assertIn("verify_windows_payload.py installer", workflow)
        self.assertIn("--portable-dir work/windows-portable", workflow)
        for unavailable_credential in (
            "RELEASE_GPG_PRIVATE_KEY_B64",
            "RELEASE_GPG_PUBLIC_KEY_B64",
            "WINDOWS_CERTIFICATE_PFX_B64",
            "MACOS_CERTIFICATE_P12_B64",
            "APPLE_NOTARY_PRIVATE_KEY_B64",
        ):
            with self.subTest(unavailable_credential=unavailable_credential):
                self.assertNotIn(unavailable_credential, workflow)

    def test_final_release_notes_gate_rejects_candidate_status(self):
        root = TOOLS.parent.parent
        workflow = (root / ".github/workflows/build.yml").read_text(encoding="utf-8")
        pattern = re.search(r"! grep -Eiq '([^']+)' \"\$NOTES\"", workflow)
        self.assertIsNotNone(pattern)
        notes = root / "doc/release-notes/release-notes-30.1.7.md"
        self.assertEqual(subprocess.run(["grep", "-Eiq", pattern.group(1), str(notes)]).returncode, 1)
        self.assertNotIn("RELEASE_NOTES_NOT_FINAL", notes.read_text(encoding="utf-8"))
        historical = root / "doc/release-notes/release-notes-30.1.5.2.md"
        self.assertEqual(subprocess.run(["grep", "-Eiq", pattern.group(1), str(historical)]).returncode, 1)
        for label in (
            "unreleased candidate", "30.1.7rc1",
            "CLIENT_VERSION_IS_RELEASE=false", "Release qualification is pending",
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                candidate = Path(temporary) / "notes.md"
                candidate.write_text(f"# Blackcoin Core 30.1.7\n{label}\n", encoding="utf-8")
                self.assertEqual(
                    subprocess.run(["grep", "-Eiq", pattern.group(1), str(candidate)]).returncode,
                    0,
                )

    def write_native_binary(self, path, platform, architecture):
        if platform == "linux":
            machine = {"x86_64": 62, "arm64": 183}[architecture]
            header = bytearray(64)
            header[:6] = b"\x7fELF\x02\x01"
            struct.pack_into("<H", header, 18, machine)
        elif platform == "macos":
            machine = {"x86_64": 0x01000007, "arm64": 0x0100000c}[architecture]
            header = bytearray(64)
            header[:4] = b"\xcf\xfa\xed\xfe"
            struct.pack_into("<I", header, 4, machine)
        elif platform == "windows":
            machine = {"x86_64": 0x8664, "arm64": 0xaa64}[architecture]
            header = bytearray(0x88)
            header[:2] = b"MZ"
            struct.pack_into("<I", header, 0x3c, 0x80)
            header[0x80:0x84] = b"PE\0\0"
            struct.pack_into("<H", header, 0x84, machine)
        else:
            raise AssertionError(f"unsupported test platform: {platform}")
        path.write_bytes(header)
        path.chmod(0o755)

    def write_windows_test_pe(self, path, imports=("KERNEL32.dll",),
                              machine=0x8664, optional_magic=0x020B,
                              delay_imports=False, import_directory_size=None):
        data = bytearray(0x800)
        pe_offset = 0x80
        optional_offset = pe_offset + 24
        optional_size = 0xF0
        section_table = optional_offset + optional_size
        section_rva = 0x1000
        section_raw = 0x200

        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, pe_offset)
        data[pe_offset:pe_offset + 4] = b"PE\0\0"
        struct.pack_into(
            "<HHIIIHH", data, pe_offset + 4,
            machine, 1, 0, 0, 0, optional_size, 0x0022,
        )
        struct.pack_into("<H", data, optional_offset, optional_magic)
        struct.pack_into("<I", data, optional_offset + 60, section_raw)
        struct.pack_into("<I", data, optional_offset + 108, 16)
        import_size = import_directory_size or (len(imports) + 1) * 20
        struct.pack_into(
            "<II", data, optional_offset + 112 + 8,
            section_rva, import_size,
        )
        if delay_imports:
            struct.pack_into(
                "<II", data, optional_offset + 112 + 13 * 8,
                section_rva + 0x380, 32,
            )

        data[section_table:section_table + 8] = b".idata\0\0"
        struct.pack_into(
            "<IIII", data, section_table + 8,
            0x500, section_rva, 0x600, section_raw,
        )
        for index, dll in enumerate(imports):
            name_rva = section_rva + 0x100 + index * 0x40
            struct.pack_into(
                "<IIIII", data, section_raw + index * 20,
                0, 0, 0, name_rva, section_rva + 0x300 + index * 8,
            )
            encoded = dll.encode("ascii") + b"\0"
            name_offset = section_raw + 0x100 + index * 0x40
            data[name_offset:name_offset + len(encoded)] = encoded
        path.write_bytes(data)

    @staticmethod
    def make_version_block(key, value=b"", value_type=0, children=()):
        encoded_key = key.encode("utf-16le") + b"\0\0"
        block = bytearray(struct.pack("<HHH", 0, 0, value_type) + encoded_key)
        block.extend(b"\0" * ((-len(block)) % 4))
        block.extend(value)
        block.extend(b"\0" * ((-len(block)) % 4))
        for child in children:
            block.extend(child)
            block.extend(b"\0" * ((-len(block)) % 4))
        value_length = len(value) // 2 if value_type == 1 else len(value)
        struct.pack_into("<HH", block, 0, len(block), value_length)
        return bytes(block)

    def write_windows_identity_pe(self, path, version="30.1.1rc2",
                                  source_sha=SOURCE_SHA, dirty="0",
                                  machine=0x8664, optional_magic=0x020B):
        strings = []
        for key, value in (
            ("FileVersion", version),
            ("ConfiguredVersion", version),
            ("ProductVersion", version),
            ("SourceCommit", source_sha),
            ("SourceDirty", dirty),
        ):
            encoded = (value + "\0").encode("utf-16le")
            strings.append(self.make_version_block(key, encoded, 1))
        string_table = self.make_version_block("040904E4", children=strings)
        string_info = self.make_version_block("StringFileInfo", children=(string_table,))
        fixed_info = struct.pack("<13I", 0xFEEF04BD, 0x00010000, *([0] * 11))
        version_info = self.make_version_block(
            "VS_VERSION_INFO", fixed_info, children=(string_info,)
        )

        data = bytearray(0x1000)
        pe_offset = 0x80
        optional_offset = pe_offset + 24
        optional_size = 0xF0
        section_table = optional_offset + optional_size
        section_rva = 0x1000
        section_raw = 0x200
        blob_relative = 0x100
        resource_size = blob_relative + len(version_info)
        raw_size = 0x800

        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, pe_offset)
        data[pe_offset:pe_offset + 4] = b"PE\0\0"
        struct.pack_into(
            "<HHIIIHH", data, pe_offset + 4,
            machine, 1, 0, 0, 0, optional_size, 0x0022,
        )
        struct.pack_into("<H", data, optional_offset, optional_magic)
        struct.pack_into("<I", data, optional_offset + 60, section_raw)
        struct.pack_into("<I", data, optional_offset + 108, 16)
        struct.pack_into(
            "<II", data, optional_offset + 112 + 2 * 8,
            section_rva, resource_size,
        )
        data[section_table:section_table + 8] = b".rsrc\0\0\0"
        struct.pack_into(
            "<IIII", data, section_table + 8,
            resource_size, section_rva, raw_size, section_raw,
        )

        # RT_VERSION -> resource id 1 -> U.S. English -> data entry.
        struct.pack_into("<HH", data, section_raw + 12, 0, 1)
        struct.pack_into("<II", data, section_raw + 16, 16, 0x80000020)
        struct.pack_into("<HH", data, section_raw + 0x20 + 12, 0, 1)
        struct.pack_into("<II", data, section_raw + 0x20 + 16, 1, 0x80000040)
        struct.pack_into("<HH", data, section_raw + 0x40 + 12, 0, 1)
        struct.pack_into("<II", data, section_raw + 0x40 + 16, 0x409, 0x60)
        struct.pack_into(
            "<IIII", data, section_raw + 0x60,
            section_rva + blob_relative, len(version_info), 1200, 0,
        )
        data[section_raw + blob_relative:
             section_raw + blob_relative + len(version_info)] = version_info
        path.write_bytes(data)

    def make_resource_bundle(self, directory, source_sha, repository,
                             provenance_manifest, repo_root):
        verifier = load_module("verify_resource_benchmark_bundle")
        manifest_hash = verifier.sha256_bytes(
            verifier.read_tracked_git_blob(
                repo_root, source_sha, provenance_manifest,
            )
        )
        epoch_source_hashes = verifier.verify_epoch_source_contract(
            repo_root, source_sha,
        )
        for runner, (platform, architecture) in verifier.EXPECTED_RUNNERS.items():
            raw = directory / f"quantum-resource-{runner}-nanobench.json"
            raw.write_text('{"results": []}\n', encoding="utf-8")
            reported_platform = {
                "linux": "Linux", "windows": "Windows", "macos": "Darwin",
            }[platform]
            reported_architecture = {
                "x86_64": "AMD64" if platform == "windows" else "x86_64",
                "arm64": "arm64",
            }[architecture]
            evidence = {
                "schema": 1,
                "source": {"repository": repository, "commit": source_sha},
                "runner": {
                    "platform": platform,
                    "architecture": architecture,
                    "reported_platform": reported_platform,
                    "reported_architecture": reported_architecture,
                    "native_execution_verified": True,
                    "binary_format": {
                        "linux": "elf", "windows": "pe", "macos": "mach-o",
                    }[platform],
                    "binary_architecture": architecture,
                    "process_translation": (
                        "not-translated" if platform == "macos" else "not-applicable"
                    ),
                },
                "inputs": {
                    "benchmark_binary_sha256": "ab" * 32,
                    "nanobench_json_sha256": verifier.sha256_file(raw),
                    "quantum_crypto_provenance_manifest_sha256": manifest_hash,
                    "epoch_source_contract_sha256": epoch_source_hashes,
                },
                "coverage": {
                    "crypto": True,
                    "large-block": True,
                    "synthetic-state": True,
                },
                "release_resource_evidence_complete": True,
            }
            (directory / f"quantum-resource-{runner}-evidence.json").write_text(
                json.dumps(evidence), encoding="utf-8"
            )

    def test_resource_bundle_requires_exact_native_platform_set(self):
        verifier = load_module("verify_resource_benchmark_bundle")
        repository = "Blackcoin-Dev/Blackcoin"
        repo_root = TOOLS.parent.parent
        source_sha = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        manifest = (
            repo_root / "contrib" / "devtools" /
            "quantum-crypto-provenance.json"
        )
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.make_resource_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )
            verifier.verify_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )

            missing = directory / "quantum-resource-linux-arm64-evidence.json"
            missing.unlink()
            with self.assertRaisesRegex(RuntimeError, "inventory differs"):
                verifier.verify_bundle(
                    directory, source_sha, repository, manifest, repo_root,
                )

    def test_resource_bundle_rejects_mislabeled_or_substituted_evidence(self):
        verifier = load_module("verify_resource_benchmark_bundle")
        repository = "Blackcoin-Dev/Blackcoin"
        repo_root = TOOLS.parent.parent
        source_sha = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        manifest = (
            repo_root / "contrib" / "devtools" /
            "quantum-crypto-provenance.json"
        )
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            self.make_resource_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )
            evidence_path = directory / "quantum-resource-linux-arm64-evidence.json"
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            evidence["runner"]["architecture"] = "x86_64"
            evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "runner mismatch"):
                verifier.verify_bundle(
                    directory, source_sha, repository, manifest, repo_root,
                )

            self.make_resource_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )
            raw_path = directory / "quantum-resource-windows-x86_64-nanobench.json"
            raw_path.write_text('{"substituted": true}\n', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "nanobench input hash mismatch"):
                verifier.verify_bundle(
                    directory, source_sha, repository, manifest, repo_root,
                )

            self.make_resource_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )
            evidence_path = directory / "quantum-resource-windows-x86_64-evidence.json"
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            evidence["inputs"]["epoch_source_contract_sha256"]["src/shadow.h"] = (
                "00" * 32
            )
            evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "epoch source contract hash mismatch"):
                verifier.verify_bundle(
                    directory, source_sha, repository, manifest, repo_root,
                )

            self.make_resource_bundle(
                directory, source_sha, repository, manifest, repo_root,
            )
            substituted_manifest = repo_root / "ci" / "release" / (
                "dependency-security-manifest.json"
            )
            with self.assertRaisesRegex(RuntimeError, "provenance hash mismatch"):
                verifier.verify_bundle(
                    directory, source_sha, repository,
                    substituted_manifest, repo_root,
                )

    def test_windows_native_binary_gate_is_allowlisted_and_artifact_bound(self):
        verifier = load_module("verify_windows_native_binary")
        repository = "Blackcoin-Dev/Blackcoin"
        source_sha = "56" * 20
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            test_binary = root / "test_blackcoin.exe"
            bench_binary = root / "bench_blackcoin.exe"
            self.write_windows_test_pe(test_binary, ("KERNEL32.dll", "WS2_32.dll"))
            self.write_windows_test_pe(bench_binary, ("KERNEL32.dll",))
            paths = [test_binary, bench_binary]

            manifest = verifier.build_manifest(paths, source_sha, repository)
            self.assertEqual(
                {record["name"] for record in manifest["binaries"]},
                {"test_blackcoin.exe", "bench_blackcoin.exe"},
            )
            expected = root / "windows-native-inputs.json"
            expected.write_text(json.dumps(manifest), encoding="utf-8")
            verifier.verify_expected(
                verifier.build_manifest(paths, source_sha, repository), expected
            )

            bench_binary.write_bytes(bench_binary.read_bytes() + b"changed")
            with self.assertRaisesRegex(RuntimeError, "differ from the cross-build"):
                verifier.verify_expected(
                    verifier.build_manifest(paths, source_sha, repository), expected
                )

            self.write_windows_test_pe(bench_binary, ("zlib1.dll",))
            with self.assertRaisesRegex(RuntimeError, "non-system or unreviewed"):
                verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(bench_binary, machine=0xAA64)
            with self.assertRaisesRegex(RuntimeError, "expected AMD64"):
                verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(bench_binary, delay_imports=True)
            with self.assertRaisesRegex(RuntimeError, "delay imports"):
                verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(
                bench_binary,
                import_directory_size=44,
            )
            verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(
                bench_binary,
                import_directory_size=verifier.MAX_IMPORT_DIRECTORY_BYTES + 1,
            )
            with self.assertRaisesRegex(RuntimeError, "byte limit"):
                verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(
                bench_binary,
                imports=("KERNEL32.dll", "WS2_32.dll"),
            )
            with mock.patch.object(verifier, "MAX_IMPORT_DESCRIPTORS", 1):
                with self.assertRaisesRegex(RuntimeError, "descriptor limit"):
                    verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(
                bench_binary,
                import_directory_size=40,
            )
            data = bytearray(bench_binary.read_bytes())
            struct.pack_into(
                "<IIIII", data, 0x200 + 20,
                0, 0, 0, 0x1100, 0x1308,
            )
            bench_binary.write_bytes(data)
            with self.assertRaisesRegex(RuntimeError, "unterminated"):
                verifier.build_manifest(paths, source_sha, repository)

            self.write_windows_test_pe(bench_binary)
            bench_binary.write_bytes(bench_binary.read_bytes()[:0x190])
            with self.assertRaisesRegex(RuntimeError, "section table is truncated"):
                verifier.build_manifest(paths, source_sha, repository)

    def test_resource_benchmark_evidence_is_source_bound_and_fail_closed(self):
        generator = load_module("generate_resource_benchmark_evidence")
        native_platform, native_architecture, _, _ = generator.native_runner_identity()
        repository = TOOLS.parent.parent
        source_sha = subprocess.run(
            ["git", "-C", str(repository), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        def result(name, unit, median, batch=1):
            return {
                "name": name,
                "unit": unit,
                "batch": batch,
                "epochs": 11,
                "minEpochTime": 0.25 / 11,
                "median(elapsed)": median,
                "medianAbsolutePercentError(elapsed)": 0.01,
                "totalTime": median * 11,
                "measurements": [
                    {"iterations": 1, "elapsed": median} for _ in range(11)
                ],
            }

        document = {
            "results": [
                result("QuantumArgon2id1MiB", "op", 0.00025),
                result("QuantumArgon2id64ClaimBlock", "proof", 0.016, 64),
                result("QuantumMLDSA44Verify", "op", 0.00005),
                result(
                    "QuantumMLDSA44MaxWeightBlock", "signature", 0.41075, 8215
                ),
                result("QuantumLargeBlockValidation32MiB", "block", 0.75),
                result(
                    "QuantumSyntheticStateApplyUndoMaxMarkers",
                    "state-transition",
                    0.2,
                ),
            ]
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            raw = root / "nanobench.json"
            binary = root / "bench_blackcoin"
            raw.write_text(json.dumps(document), encoding="utf-8")
            self.write_native_binary(binary, native_platform, native_architecture)
            evidence = generator.generate_evidence(
                nanobench_json=raw,
                binary=binary,
                source_sha=source_sha,
                repo_root=repository,
                repository="Blackcoin-Dev/Blackcoin",
                platform=native_platform,
                architecture=native_architecture,
                toolchain="GCC 11.4.0",
                compiler_flags="-O2 -g",
                build_profile="native-test",
                minimum_runtime_ms=250,
                provenance_manifest=(
                    TOOLS.parent.parent /
                    "contrib" / "devtools" / "quantum-crypto-provenance.json"
                ),
                required_domains={"crypto", "large-block", "synthetic-state"},
            )
            self.assertTrue(evidence["coverage"]["crypto"])
            self.assertTrue(evidence["coverage"]["large-block"])
            self.assertTrue(evidence["coverage"]["synthetic-state"])
            self.assertTrue(evidence["release_resource_evidence_complete"])
            self.assertTrue(evidence["runner"]["native_execution_verified"])
            self.assertEqual(
                evidence["runner"]["binary_architecture"], native_architecture
            )
            self.assertEqual(
                evidence["inputs"]["benchmark_binary_sha256"],
                generator.sha256_file(binary),
            )
            self.assertEqual(
                evidence["inputs"]["nanobench_json_sha256"],
                generator.sha256_file(raw),
            )
            provenance_manifest = (
                TOOLS.parent.parent / "contrib" / "devtools" /
                "quantum-crypto-provenance.json"
            )
            provenance_hash = evidence["inputs"][
                "quantum_crypto_provenance_manifest_sha256"
            ]
            self.assertEqual(
                provenance_hash,
                generator.sha256_bytes(
                    generator.read_tracked_git_blob(
                        repository, source_sha, provenance_manifest,
                    )
                ),
            )

            binary.write_bytes(b"not-an-executable")
            with self.assertRaisesRegex(RuntimeError, "binary format"):
                generator.generate_evidence(
                    nanobench_json=raw,
                    binary=binary,
                    source_sha=source_sha,
                    repo_root=repository,
                    repository="Blackcoin-Dev/Blackcoin",
                    platform=native_platform,
                    architecture=native_architecture,
                    toolchain="GCC 11.4.0",
                    compiler_flags="-O2 -g",
                    build_profile="native-test",
                    minimum_runtime_ms=250,
                    provenance_manifest=(
                        TOOLS.parent.parent / "contrib" / "devtools" /
                        "quantum-crypto-provenance.json"
                    ),
                    required_domains={"crypto", "large-block", "synthetic-state"},
                )
            self.write_native_binary(binary, native_platform, native_architecture)
            argon_bound = evidence["derived_upper_bounds"]["shadow_pow_argon2_block"]
            mldsa_bound = evidence["derived_upper_bounds"]["quantum_mldsa_block"]
            self.assertEqual(
                argon_bound["maximum_evaluations"], 64
            )
            self.assertEqual(
                mldsa_bound["maximum_verifications"], 8215
            )
            large_block_bound = evidence["derived_upper_bounds"][
                "large_block_validation"
            ]
            self.assertEqual(large_block_bound["maximum_weight"], 32_000_000)
            self.assertEqual(
                large_block_bound["maximum_serialized_size"], 32_000_000
            )
            self.assertEqual(
                large_block_bound["measured_fixture_quantum_inputs"], 8198
            )
            self.assertEqual(
                large_block_bound["measured_fixture_weight"], 31_997_596
            )
            self.assertEqual(
                large_block_bound["measured_fixture_serialized_size"],
                30_988_642,
            )
            self.assertIn(evidence["runner"]["endianness"], ("little", "big"))
            self.assertEqual(evidence["build"]["compiler_flags"], "-O2 -g")
            self.assertEqual(evidence["build"]["profile"], "native-test")
            self.assertEqual(evidence["build"]["minimum_benchmark_runtime_ms"], 250)
            self.assertRegex(
                evidence["inputs"]["quantum_crypto_provenance_manifest_sha256"],
                r"^[0-9a-f]{64}$",
            )
            self.assertEqual(
                evidence["consensus_limits"]["minimum_quantum_input_weight"], 3903
            )
            synthetic_bound = evidence["derived_upper_bounds"][
                "synthetic_state_apply_undo"
            ]
            self.assertEqual(
                synthetic_bound["authenticated_whitelist_snapshot_height"],
                5_945_000,
            )
            self.assertEqual(
                synthetic_bound["authenticated_whitelist_entries"], 687
            )
            self.assertEqual(synthetic_bound["maximum_pow_claims"], 64)
            self.assertEqual(synthetic_bound["maximum_synthetic_claims"], 751)
            self.assertEqual(synthetic_bound["maximum_claim_family_coins"], 2253)
            self.assertEqual(synthetic_bound["maximum_muhash_insertions"], 1502)
            self.assertEqual(synthetic_bound["measured_median_seconds"], 0.2)
            self.assertEqual(
                synthetic_bound["measured_maximum_epoch_seconds"], 0.2
            )
            self.assertEqual(synthetic_bound["maximum_allowed_seconds"], 2.0)
            epoch = evidence["derived_upper_bounds"]["full_gold_rush_epoch"]
            self.assertEqual(epoch["schedule"]["blocks"], 243_000)
            self.assertEqual(
                epoch["schedule"]["legacy_allocation_blocks"], 43_200
            )
            self.assertEqual(
                epoch["schedule"]["canonical_reimbursement_blocks"], 199_800
            )
            self.assertEqual(
                epoch["claim_operations"]["canonical_687_entry_fixture"]
                ["maximum_claims"],
                179_771_400,
            )
            self.assertEqual(
                epoch["claim_operations"]["canonical_687_entry_fixture"]
                ["maximum_claim_family_records"],
                539_314_200,
            )
            self.assertEqual(
                epoch["claim_operations"]["canonical_687_entry_fixture"]
                ["maximum_muhash_insertions"],
                359_542_800,
            )
            protocol_claims = epoch["claim_operations"] \
                ["protocol_source_envelope"]
            self.assertEqual(
                protocol_claims["maximum_claims_per_block"], 133_335
            )
            self.assertEqual(
                protocol_claims["maximum_claims"], 32_400_405_000
            )
            footprint = epoch["serialized_chainstate_batch_payload"]
            self.assertEqual(footprint["claim_family_bytes"], 509)
            logical_buckets = footprint["logical_proof_bucket"]
            self.assertEqual(logical_buckets["retained_blocks"], 199_800)
            self.assertEqual(
                logical_buckets["empty"]["batch_payload_bytes"], 98
            )
            self.assertEqual(
                logical_buckets["one_id"]["batch_payload_bytes"], 130
            )
            self.assertEqual(
                logical_buckets["maximum_64_ids"]["batch_payload_bytes"],
                2_150,
            )
            self.assertEqual(
                logical_buckets["maximum_full_epoch_batch_payload_bytes"],
                429_570_000,
            )
            self.assertEqual(
                footprint["canonical_p2pkh_fixture"]
                ["full_epoch_retained_append_only_payload_bytes"],
                103_622_484_600,
            )
            self.assertEqual(
                footprint["protocol_source_envelope"]
                ["full_epoch_retained_append_only_payload_bytes"],
                24_754_927_050_000,
            )
            self.assertFalse(footprint["physical_leveldb_disk_bound_established"])
            self.assertFalse(
                epoch["replay"]["full_replay_wall_clock_bound_established"]
            )
            self.assertEqual(
                epoch["replay"]
                ["protocol_source_envelope_maximum_claim_applications"],
                32_400_405_000,
            )
            self.assertEqual(epoch["issue_13_disposition"], "partial")
            self.assertEqual(
                set(evidence["inputs"]["epoch_source_contract_sha256"]),
                {
                    "src/shadow.h",
                    "src/shadow.cpp",
                    "src/serialize.h",
                    "src/consensus/consensus.h",
                    "src/consensus/quantum_witness.h",
                    "src/consensus/amount.h",
                    "src/script/script.h",
                    "src/coins.h",
                    "src/txdb.cpp",
                    "src/txdb.h",
                    "src/compressor.h",
                    "src/compressor.cpp",
                    "src/kernel/chainparams.cpp",
                    "src/bench/quantum_crypto.cpp",
                    "src/dbwrapper.cpp",
                    "src/node/caches.cpp",
                    "src/test/shadow_tests.cpp",
                },
            )

            synthetic_result = document["results"].pop()
            raw.write_text(json.dumps(document), encoding="utf-8")
            partial_evidence = generator.generate_evidence(
                nanobench_json=raw,
                binary=binary,
                source_sha=source_sha,
                repo_root=repository,
                repository="Blackcoin-Dev/Blackcoin",
                platform=native_platform,
                architecture=native_architecture,
                toolchain="GCC 11.4.0",
                compiler_flags="-O2 -g",
                build_profile="native-test",
                minimum_runtime_ms=250,
                provenance_manifest=(
                    TOOLS.parent.parent /
                    "contrib" / "devtools" / "quantum-crypto-provenance.json"
                ),
                required_domains={"crypto", "large-block"},
            )
            self.assertFalse(partial_evidence["coverage"]["synthetic-state"])
            self.assertFalse(
                partial_evidence["release_resource_evidence_complete"]
            )
            with self.assertRaisesRegex(RuntimeError, "synthetic-state"):
                generator.generate_evidence(
                    nanobench_json=raw,
                    binary=binary,
                    source_sha=source_sha,
                    repo_root=repository,
                    repository="Blackcoin-Dev/Blackcoin",
                    platform=native_platform,
                    architecture=native_architecture,
                    toolchain="GCC 11.4.0",
                    compiler_flags="-O2 -g",
                    build_profile="native-test",
                    minimum_runtime_ms=250,
                    provenance_manifest=(
                        TOOLS.parent.parent /
                        "contrib" / "devtools" / "quantum-crypto-provenance.json"
                    ),
                    required_domains={"crypto", "large-block", "synthetic-state"},
                )
            document["results"].append(synthetic_result)

            rejected_seconds = 2.000001
            synthetic_result["median(elapsed)"] = rejected_seconds
            synthetic_result["totalTime"] = rejected_seconds * 11
            for measurement in synthetic_result["measurements"]:
                measurement["elapsed"] = rejected_seconds
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "exceeds the enforced"):
                generator.generate_evidence(
                    nanobench_json=raw,
                    binary=binary,
                    source_sha=source_sha,
                    repo_root=repository,
                    repository="Blackcoin-Dev/Blackcoin",
                    platform=native_platform,
                    architecture=native_architecture,
                    toolchain="GCC 11.4.0",
                    compiler_flags="-O2 -g",
                    build_profile="native-test",
                    minimum_runtime_ms=250,
                    provenance_manifest=(
                        TOOLS.parent.parent /
                        "contrib" / "devtools" /
                        "quantum-crypto-provenance.json"
                    ),
                    required_domains={
                        "crypto", "large-block", "synthetic-state"
                    },
                )
            synthetic_result["median(elapsed)"] = 0.2
            synthetic_result["totalTime"] = 0.2 * 11
            for measurement in synthetic_result["measurements"]:
                measurement["elapsed"] = 0.2

            # A fast median cannot hide one transition beyond the hard ceiling.
            rejected_seconds = 2.000001
            synthetic_result["measurements"][0]["elapsed"] = rejected_seconds
            synthetic_result["totalTime"] = rejected_seconds + 0.2 * 10
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "maximum epoch"):
                generator.generate_evidence(
                    nanobench_json=raw,
                    binary=binary,
                    source_sha=source_sha,
                    repo_root=repository,
                    repository="Blackcoin-Dev/Blackcoin",
                    platform=native_platform,
                    architecture=native_architecture,
                    toolchain="GCC 11.4.0",
                    compiler_flags="-O2 -g",
                    build_profile="native-test",
                    minimum_runtime_ms=250,
                    provenance_manifest=(
                        TOOLS.parent.parent /
                        "contrib" / "devtools" /
                        "quantum-crypto-provenance.json"
                    ),
                    required_domains={
                        "crypto", "large-block", "synthetic-state"
                    },
                )
            synthetic_result["measurements"][0]["elapsed"] = 0.2
            synthetic_result["totalTime"] = 0.2 * 11

            document["results"].append(document["results"][0])
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "duplicate nanobench result"):
                generator.parse_measurements(
                    raw, {"crypto", "large-block", "synthetic-state"}, 250
                )

            document["results"].pop()
            document["results"][1]["batch"] = 63
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "expected 64"):
                generator.parse_measurements(
                    raw, {"crypto", "large-block", "synthetic-state"}, 250
                )

            document["results"][1]["batch"] = 64
            document["results"][0]["median(elapsed)"] *= 2
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "median does not match"):
                generator.parse_measurements(
                    raw, {"crypto", "large-block", "synthetic-state"}, 250
                )

            document["results"][0]["median(elapsed)"] /= 2
            document["results"][0]["totalTime"] *= 2
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "total time does not match"):
                generator.parse_measurements(
                    raw, {"crypto", "large-block", "synthetic-state"}, 250
                )

            document["results"][0]["totalTime"] /= 2
            document["results"].append(result("UnexpectedQuantumBenchmark", "op", 1.0))
            raw.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "benchmark set mismatch"):
                generator.parse_measurements(
                    raw, {"crypto", "large-block", "synthetic-state"}, 250
                )

            with self.assertRaisesRegex(RuntimeError, "repository must be exactly"):
                generator.verify_source_checkout(repository, "fork/Blackcoin", source_sha)
            with self.assertRaisesRegex(RuntimeError, "source commit mismatch"):
                generator.verify_source_checkout(
                    repository, "Blackcoin-Dev/Blackcoin", "f" * 40
                )

    def test_resource_benchmark_source_checkout_rejects_dirty_inputs(self):
        generator = load_module("generate_resource_benchmark_evidence")
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            tracked = repository / "tracked.cpp"
            tracked.write_text("committed\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repository), "add", "tracked.cpp"], check=True)
            subprocess.run(
                [
                    "git", "-C", str(repository),
                    "-c", "user.name=Blackcoin-Dev",
                    "-c", "user.email=298119138+Blackcoin-Dev@users.noreply.github.com",
                    "commit", "-q", "-m", "fixture",
                ],
                check=True,
            )
            source_sha = subprocess.run(
                ["git", "-C", str(repository), "rev-parse", "HEAD"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            generator.verify_source_checkout(
                repository, "Blackcoin-Dev/Blackcoin", source_sha
            )

            tracked.write_text("modified\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "tracked changes"):
                generator.verify_source_checkout(
                    repository, "Blackcoin-Dev/Blackcoin", source_sha
                )

            tracked.write_text("committed\n", encoding="utf-8")
            raw = repository / "nanobench.json"
            raw.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "unexpected untracked"):
                generator.verify_source_checkout(
                    repository, "Blackcoin-Dev/Blackcoin", source_sha
                )
            generator.verify_source_checkout(
                repository, "Blackcoin-Dev/Blackcoin", source_sha,
                allowed_untracked=(raw,),
            )

    def test_tracked_input_hash_uses_commit_blob_across_lf_and_crlf(self):
        generator = load_module("generate_resource_benchmark_evidence")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            subprocess.run(["git", "init", "-q", repository], check=True)
            manifest = repository / "manifest.json"
            lf_content = b'{\n  "schema": 1\n}\n'
            manifest.write_bytes(lf_content)
            subprocess.run(
                ["git", "-C", repository, "add", "manifest.json"], check=True,
            )
            subprocess.run(
                [
                    "git", "-C", repository,
                    "-c", "user.name=Blackcoin-Dev",
                    "-c", (
                        "user.email="
                        "298119138+Blackcoin-Dev@users.noreply.github.com"
                    ),
                    "commit", "-q", "-m", "fixture",
                ],
                check=True,
            )
            source_sha = generator.repository_head(repository)
            canonical = generator.read_tracked_git_blob(
                repository, source_sha, manifest,
            )
            self.assertEqual(canonical, lf_content)

            crlf_content = lf_content.replace(b"\n", b"\r\n")
            manifest.write_bytes(crlf_content)
            self.assertNotEqual(
                generator.sha256_file(manifest),
                generator.sha256_bytes(canonical),
            )
            self.assertEqual(
                generator.read_tracked_git_blob(
                    repository, source_sha, manifest,
                ),
                lf_content,
            )

            untracked = repository / "untracked.json"
            untracked.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "not a blob"):
                generator.read_tracked_git_blob(
                    repository, source_sha, untracked,
                )

            outside = root / "outside.json"
            outside.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "outside repository"):
                generator.read_tracked_git_blob(
                    repository, source_sha, outside,
                )

    def test_full_epoch_bound_arithmetic_is_fail_closed(self):
        generator = load_module("generate_resource_benchmark_evidence")
        bounds = generator.calculate_full_epoch_bounds()
        self.assertEqual(
            bounds["serialized_chainstate_batch_payload"]
            ["canonical_p2pkh_fixture"]["maximum_active_undo"],
            {"blob_bytes": 46_890, "shards": 6,
             "batch_payload_bytes": 47_696},
        )
        self.assertEqual(
            bounds["serialized_chainstate_batch_payload"]
            ["protocol_source_envelope"]["maximum_active_undo"],
            {"blob_bytes": 33_553_408, "shards": 4_195,
             "batch_payload_bytes": 34_002_437},
        )
        self.assertEqual(
            bounds["replay"]
            ["sum_of_per_block_apply_undo_thresholds_seconds"],
            486_000.0,
        )
        source_repository = TOOLS.parent.parent
        source_sha = generator.repository_head(source_repository)
        source_hashes = generator.verify_epoch_source_contract(
            source_repository, source_sha,
        )
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}", digest)
                            for digest in source_hashes.values()))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q", root], check=True)
            for relative in source_hashes:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((TOOLS.parent.parent / relative).read_bytes())
            subprocess.run(["git", "-C", root, "add", "."], check=True)
            subprocess.run(
                [
                    "git", "-C", root,
                    "-c", "user.name=Blackcoin-Dev",
                    "-c", (
                        "user.email="
                        "298119138+Blackcoin-Dev@users.noreply.github.com"
                    ),
                    "commit", "-q", "-m", "epoch fixture",
                ],
                check=True,
            )
            fixture_sha = generator.repository_head(root)
            self.assertEqual(
                generator.verify_epoch_source_contract(root, fixture_sha),
                source_hashes,
            )

            for relative in source_hashes:
                target = root / relative
                target.write_bytes(
                    target.read_bytes().replace(b"\r\n", b"\n").replace(
                        b"\n", b"\r\n",
                    )
                )
            self.assertEqual(
                generator.verify_epoch_source_contract(root, fixture_sha),
                source_hashes,
            )

            shadow = root / "src" / "shadow.h"
            shadow.write_text(
                shadow.read_text(encoding="utf-8").replace(
                    "MAINNET_SHADOW_HALVING_INTERVAL_BLOCKS = 43200",
                    "MAINNET_SHADOW_HALVING_INTERVAL_BLOCKS = 43201",
                ),
                encoding="utf-8",
            )
            subprocess.run(
                ["git", "-C", root, "add", "src/shadow.h"], check=True,
            )
            subprocess.run(
                [
                    "git", "-C", root,
                    "-c", "user.name=Blackcoin-Dev",
                    "-c", (
                        "user.email="
                        "298119138+Blackcoin-Dev@users.noreply.github.com"
                    ),
                    "commit", "-q", "-m", "alter epoch source",
                ],
                check=True,
            )
            altered_sha = generator.repository_head(root)
            with self.assertRaisesRegex(
                    RuntimeError, "epoch-bound source contract changed"):
                generator.verify_epoch_source_contract(root, altered_sha)
    def test_resource_benchmark_rejects_emulated_platform_identity(self):
        generator = load_module("generate_resource_benchmark_evidence")
        native_platform, native_architecture, _, _ = generator.native_runner_identity()
        self.assertEqual(
            generator.verify_native_runner(native_platform, native_architecture),
            (generator.host_platform.system(), generator.host_platform.machine()),
        )
        wrong_architecture = "arm64" if native_architecture == "x86_64" else "x86_64"
        with self.assertRaisesRegex(RuntimeError, "is not native"):
            generator.verify_native_runner(native_platform, wrong_architecture)
        wrong_platform = "windows" if native_platform != "windows" else "linux"
        with self.assertRaisesRegex(RuntimeError, "is not native"):
            generator.verify_native_runner(wrong_platform, native_architecture)

        for value in ("", "0"):
            with self.subTest(macos_translation=value or "intel-oid-absent"):
                completed = subprocess.CompletedProcess(
                    ["sysctl"], 0, stdout=value + "\n", stderr=""
                )
                with mock.patch.object(generator.subprocess, "run",
                                       return_value=completed):
                    self.assertEqual(
                        generator.verify_process_not_translated("macos"),
                        "not-translated",
                    )
        completed = subprocess.CompletedProcess(
            ["sysctl"], 0, stdout="1\n", stderr=""
        )
        with mock.patch.object(generator.subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(RuntimeError, "Rosetta"):
                generator.verify_process_not_translated("macos")

    def test_resource_benchmark_normalizes_supported_native_runners(self):
        generator = load_module("generate_resource_benchmark_evidence")
        cases = (
            ("Linux", "aarch64", "linux", "arm64"),
            ("Linux", "x86_64", "linux", "x86_64"),
            ("Darwin", "arm64", "macos", "arm64"),
            ("Darwin", "x86_64", "macos", "x86_64"),
            ("Windows", "AMD64", "windows", "x86_64"),
        )
        for system, machine, expected_platform, expected_architecture in cases:
            with self.subTest(system=system, machine=machine):
                with mock.patch.object(generator.host_platform, "system",
                                       return_value=system):
                    with mock.patch.object(generator.host_platform, "machine",
                                           return_value=machine):
                        self.assertEqual(
                            generator.native_runner_identity(),
                            (expected_platform, expected_architecture,
                             system, machine),
                        )

        with mock.patch.object(generator.host_platform, "system",
                               return_value="UnknownOS"):
            with self.assertRaisesRegex(RuntimeError,
                                        "unsupported native benchmark platform"):
                generator.native_runner_identity()

    def test_expensive_pr_gate_jobs_require_policy_and_lint(self):
        workflow = (
            TOOLS.parent.parent / ".github/workflows/pr-gate.yml"
        ).read_text(encoding="utf-8")
        jobs = dict(re.findall(
            r"(?ms)^  ([a-z0-9-]+):\n(.*?)(?=^  [a-z0-9-]+:\n|\Z)",
            workflow.split("\njobs:\n", 1)[1],
        ))
        for job in (
            "native-build-and-unit",
            "native-linux-arm64-crypto",
            "windows-crypto-cross-build",
            "native-macos-crypto",
            "sanitizer-gates",
            "fuzz-smoke",
        ):
            with self.subTest(job=job):
                self.assertIn(job, jobs)
                self.assertRegex(jobs[job], r"(?m)^    needs: policy-and-lint$")
                self.assertNotRegex(
                    jobs[job], r"(?m)^    if:.*\b(?:always|failure|cancelled)\s*\("
                )

    def test_resource_benchmark_workflow_measures_and_does_not_overclaim(self):
        root = TOOLS.parent.parent
        gate = (root / ".github" / "workflows" / "pr-gate.yml").read_text(
            encoding="utf-8"
        )
        release = (root / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )
        benchmark_source = (root / "src" / "bench" / "quantum_crypto.cpp").read_text(
            encoding="utf-8"
        )
        for benchmark in (
            "QuantumArgon2id1MiB",
            "QuantumArgon2id64ClaimBlock",
            "QuantumMLDSA44Verify",
            "QuantumMLDSA44MaxWeightBlock",
            "QuantumLargeBlockValidation32MiB",
            "QuantumSyntheticStateApplyUndoMaxMarkers",
        ):
            with self.subTest(benchmark=benchmark):
                self.assertIn(f"BENCHMARK({benchmark}", benchmark_source)
        self.assertIn("GetSizeOfCompactSize(ML_DSA::SIGNATURE_BYTES)", benchmark_source)
        self.assertIn("GetSizeOfCompactSize(ML_DSA::PUBLICKEY_BYTES)", benchmark_source)
        self.assertIn("static_assert(MIN_QUANTUM_INPUT_WEIGHT == 3903)", benchmark_source)
        self.assertIn("SHADOW_ARGON2_TIME_COST", benchmark_source)
        self.assertIn("SHADOW_ARGON2_MEMORY_KIB", benchmark_source)
        self.assertIn("SHADOW_ARGON2_LANES", benchmark_source)
        self.assertIn("bench.batch(MAX_SHADOW_POW_EVALS_PER_BLOCK)", benchmark_source)
        self.assertIn("bench.batch(MAX_BLOCK_MLDSA_VERIFICATIONS)", benchmark_source)
        self.assertIn("V4_MAX_BLOCK_WEIGHT - block_weight", benchmark_source)
        self.assertIn("CheckInputScripts", benchmark_source)
        self.assertIn("Argon2 single-operation benchmark failed", benchmark_source)
        self.assertIn("ML-DSA single-operation benchmark failed", benchmark_source)
        self.assertIn("resource-benchmarks-linux:", gate)
        self.assertIn("native-linux-arm64-crypto:", gate)
        self.assertIn("native-linux-arm64-ubsan:", gate)
        self.assertIn("runs-on: ubuntu-24.04-arm", gate)
        self.assertIn("native-windows-crypto:", gate)
        self.assertIn("runs-on: windows-2025", gate)
        self.assertEqual(gate.count("verify_windows_native_binary.py"), 2)
        self.assertIn("windows-native-inputs.json", gate)
        self.assertNotIn("libstdc\\+\\+-6", gate)
        self.assertIn("--platform windows", gate)
        self.assertIn("--architecture arm64", gate)
        self.assertIn("--architecture x86_64", gate)
        self.assertIn("crc32c_accepts_unaligned_arm64_input", gate)
        self.assertIn("--require-domain large-block", gate)
        self.assertIn("--require-domain synthetic-state", gate)
        self.assertIn("MAXIMUM_MAINNET_SYNTHETIC_CLAIMS == 751", benchmark_source)
        self.assertIn("ApplyShadowBlockResult", benchmark_source)
        self.assertIn("UndoShadowBlock", benchmark_source)
        self.assertIn("SyntheticStateIdentity", benchmark_source)
        self.assertIn("quantum-resource-benchmarks-macos-", gate)
        self.assertIn('--compiler-flags="$cxxflags"', gate)
        self.assertIn('--repository "$GITHUB_REPOSITORY"', gate)
        self.assertIn("--repo-root .", gate)
        self.assertIn("--build-profile native-debug-lockorder", gate)
        self.assertIn("--build-profile native-walletless-default", gate)
        self.assertIn("--minimum-runtime-ms 250", gate)
        self.assertIn("--provenance-manifest", gate)
        self.assertIn("uses: ./.github/workflows/pr-gate.yml", release)
        self.assertIn("corrective_fast_path: false", release)
        self.assertIn("Verify independent byte-for-byte rebuilds", release)
        self.assertIn("$ASSET_PREFIX-REPRODUCIBILITY.txt", release)
        self.assertNotIn("pattern: quantum-resource-benchmarks-*", release)
        self.assertNotIn(
            "python3 ci/release/verify_resource_benchmark_bundle.py",
            release,
        )

    def test_quantum_crypto_provenance_is_mandatory_and_retained(self):
        root = TOOLS.parent.parent
        workflow = (root / ".github" / "workflows" / "pr-gate.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("crypto-source-provenance:", workflow)
        self.assertIn("--fetch-upstream", workflow)
        self.assertIn("--require-upstream", workflow)
        self.assertIn('--repository "$GITHUB_REPOSITORY"', workflow)
        self.assertIn('--source-commit "$TARGET_SHA"', workflow)
        self.assertIn("quantum-crypto-provenance-${{ env.TARGET_SHA }}", workflow)
        release_workflow = (root / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("uses: ./.github/workflows/pr-gate.yml", release_workflow)
        self.assertIn("corrective_fast_path: false", release_workflow)
        self.assertIn("run_extended_functional:", release_workflow)
        self.assertIn("Verify independent byte-for-byte rebuilds", release_workflow)
        self.assertIn("$ASSET_PREFIX-REPRODUCIBILITY.txt", release_workflow)
        self.assertIn('builders = ("primary", "verifier")', release_workflow)
        self.assertNotIn(
            'builders = ("primary",) if os.environ["PUBLISH"] == "true"',
            release_workflow,
        )
        self.assertNotIn("INHERITED_UNCHANGED_CORE_TEST_EVIDENCE", release_workflow)
        self.assertNotIn("INHERITED-CORE-EVIDENCE", release_workflow)

        manifest = json.loads(
            (root / "contrib" / "devtools" / "quantum-crypto-provenance.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertIn(manifest["wycheproof"]["commit"], manifest["wycheproof"]["source_url"])
        self.assertTrue(manifest["wycheproof"]["source_url"].startswith("https://"))
        self.assertEqual(
            manifest["liboqs"]["upstream_files"]["src/common/rand/rand.c"],
            "744cf859858fbf0591138f6921e10f910bcdcc4a4a6a7defc871f8d085647b19",
        )
        self.assertEqual(
            manifest["liboqs"]["upstream_files"]["src/common/rand/rand.h"],
            "e38e720b1680d51f6f87b9a2985b97e1530b476cc5f9c68dc62e4d7682915457",
        )

    def test_quantum_crypto_downloader_rejects_untrusted_or_wrong_bytes(self):
        verifier = load_path(
            "verify_quantum_crypto_sources",
            TOOLS.parent.parent / "contrib" / "devtools" / "verify-quantum-crypto-sources.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source.bin"
            with self.assertRaisesRegex(SystemExit, "untrusted upstream URL"):
                verifier.download_pinned(
                    "http://raw.githubusercontent.com/example/source",
                    hashlib.sha256(b"expected").hexdigest(),
                    destination,
                )

            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.__exit__.return_value = False
            response.geturl.return_value = "https://raw.githubusercontent.com/example/source"
            response.headers = {"Content-Length": "5"}
            response.read.side_effect = [b"wrong", b""]
            with mock.patch.object(verifier.urllib.request, "urlopen", return_value=response):
                with self.assertRaisesRegex(SystemExit, "expected"):
                    verifier.download_pinned(
                        "https://raw.githubusercontent.com/example/source",
                        hashlib.sha256(b"expected").hexdigest(),
                        destination,
                    )
            self.assertFalse(destination.exists())

    def test_quantum_crypto_rng_policy_rejects_production_hook_mutation(self):
        verifier = load_path(
            "verify_quantum_crypto_rng_policy",
            TOOLS.parent.parent / "contrib" / "devtools" / "verify-quantum-crypto-sources.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "src" / "test").mkdir(parents=True)
            (root / "src" / "good.cpp").write_text(
                "void UsePinnedRandomness() {}\n", encoding="utf-8"
            )
            (root / "src" / "test" / "fixture.cpp").write_text(
                "void OQS_randombytes_switch_algorithm();\n", encoding="utf-8"
            )
            policy = verifier.verify_no_rng_hook_mutation(root)
            self.assertEqual(policy["files_scanned"], 1)
            self.assertEqual(policy["violations"], [])

            (root / "src" / "bad.cpp").write_text(
                "void f() { OQS_randombytes_custom_algorithm(nullptr); }\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(SystemExit, "may not replace or switch"):
                verifier.verify_no_rng_hook_mutation(root)

    def test_quantum_crypto_kat_must_match_fresh_regeneration(self):
        verifier = load_path(
            "verify_quantum_crypto_kat",
            TOOLS.parent.parent / "contrib" / "devtools" / "verify-quantum-crypto-sources.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tools = root / "contrib" / "devtools"
            crypto = root / "src" / "crypto"
            tools.mkdir(parents=True)
            crypto.mkdir(parents=True)
            source = root / "pinned.json"
            source.write_bytes(b"freshly-generated-header\n")
            (tools / "gen-mldsa44-kat.py").write_text(
                "from pathlib import Path\n"
                "import sys\n"
                "Path(sys.argv[2]).write_bytes(Path(sys.argv[1]).read_bytes())\n",
                encoding="utf-8",
            )
            checked_in = crypto / "mldsa_kat.h"
            checked_in.write_bytes(source.read_bytes())
            self.assertEqual(
                verifier.verify_generated_kat(root, source),
                hashlib.sha256(source.read_bytes()).hexdigest(),
            )

            checked_in.write_bytes(b"stale-or-tampered-header\n")
            with self.assertRaisesRegex(SystemExit, "differs from the freshly regenerated"):
                verifier.verify_generated_kat(root, source)

    def test_quantum_crypto_kat_generator_writes_canonical_lf(self):
        repo = TOOLS.parent.parent
        generator = load_path(
            "gen_mldsa44_kat", repo / "contrib" / "devtools" / "gen-mldsa44-kat.py"
        )
        valid = {"tcId": 20, "result": "valid", "flags": ["ValidSignature"],
                 "msg": "11" * 32, "sig": "22" * 2420}
        noncanonical = {"tcId": 15, "result": "invalid",
                        "flags": ["InvalidHintsEncoding"],
                        "msg": "33" * 32, "sig": "44" * 2420}
        document = {"algorithm": "ML-DSA-44", "testGroups": [
            {"publicKey": "AB" * 1312, "tests": [valid, noncanonical]}
        ]}

        def host_crlf_write_text(path, data, encoding=None, errors=None, newline=None):
            # Emulate Windows text mode on every host, so the test fails on
            # Linux and macOS too if the generator goes back to text output.
            self.assertEqual(encoding, "utf-8")
            with open(path, "w", encoding="utf-8", errors=errors,
                      newline="\r\n" if newline is None else newline) as handle:
                return handle.write(data)

        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "vectors.json"
            target = Path(temporary) / "mldsa_kat.h"
            raw = json.dumps(document).encode("utf-8")
            source.write_bytes(raw)
            with mock.patch.object(generator, "SOURCE_SHA256",
                                   hashlib.sha256(raw).hexdigest()), \
                    mock.patch.object(Path, "write_text", host_crlf_write_text), \
                    mock.patch.object(sys, "argv",
                                      ["gen-mldsa44-kat.py", str(source), str(target)]):
                generator.main()
            output = target.read_bytes()

        self.assertNotIn(b"\r", output)
        self.assertTrue(output.endswith(b"#endif // BITCOIN_CRYPTO_MLDSA_KAT_H\n"))
        self.assertFalse(output.endswith(b"\n\n"))
        self.assertTrue(output.startswith(
            b"// Generated by contrib/devtools/gen-mldsa44-kat.py; do not edit.\n"
        ))
        self.assertIn(b'inline constexpr char PUBLIC_KEY_HEX[] =\n    "abab', output)

    def test_quantum_crypto_kat_fixture_is_lf_in_every_checkout(self):
        repo = TOOLS.parent.parent
        attributes = subprocess.run(
            ["git", "-C", str(repo), "check-attr", "text", "eol", "--",
             "src/crypto/mldsa_kat.h", "contrib/devtools/gen-mldsa44-kat.py"],
            check=True, capture_output=True, text=True,
        ).stdout.splitlines()
        self.assertEqual(attributes, [
            "src/crypto/mldsa_kat.h: text: set",
            "src/crypto/mldsa_kat.h: eol: lf",
            "contrib/devtools/gen-mldsa44-kat.py: text: set",
            "contrib/devtools/gen-mldsa44-kat.py: eol: lf",
        ])

    def test_quantum_crypto_evidence_rejects_repository_or_commit_mismatch(self):
        verifier = load_path(
            "verify_quantum_crypto_source_binding",
            TOOLS.parent.parent / "contrib" / "devtools" / "verify-quantum-crypto-sources.py",
        )
        clean = (
            subprocess.CompletedProcess([], 0, stdout=SOURCE_SHA + "\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout="", stderr=""),
        )
        with mock.patch.object(verifier.subprocess, "run", side_effect=clean):
            self.assertEqual(
                verifier.verify_source_checkout(
                    Path("/checkout"), "Blackcoin-Dev/Blackcoin", SOURCE_SHA
                ),
                {"repository": "Blackcoin-Dev/Blackcoin", "commit": SOURCE_SHA},
            )
        with self.assertRaisesRegex(SystemExit, "repository must be exactly"):
            verifier.verify_source_checkout(Path("/checkout"), "fork/Blackcoin", SOURCE_SHA)
        mismatch = (
            subprocess.CompletedProcess([], 0, stdout="f" * 40 + "\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout="", stderr=""),
        )
        with mock.patch.object(verifier.subprocess, "run", side_effect=mismatch):
            with self.assertRaisesRegex(SystemExit, "source commit mismatch"):
                verifier.verify_source_checkout(
                    Path("/checkout"), "Blackcoin-Dev/Blackcoin", SOURCE_SHA
                )
        dirty = (
            subprocess.CompletedProcess([], 0, stdout=SOURCE_SHA + "\n", stderr=""),
            subprocess.CompletedProcess([], 0, stdout=" M src/crypto/mldsa.cpp\n", stderr=""),
        )
        with mock.patch.object(verifier.subprocess, "run", side_effect=dirty):
            with self.assertRaisesRegex(SystemExit, "not clean"):
                verifier.verify_source_checkout(
                    Path("/checkout"), "Blackcoin-Dev/Blackcoin", SOURCE_SHA
                )

    def test_quantum_crypto_evidence_records_exact_source_identity(self):
        verifier = load_path(
            "verify_quantum_crypto_evidence_writer",
            TOOLS.parent.parent / "contrib" / "devtools" / "verify-quantum-crypto-sources.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root / "manifest.json"
            evidence = root / "evidence.json"
            manifest.write_text("{}\n", encoding="utf-8")
            source = {"repository": "Blackcoin-Dev/Blackcoin", "commit": SOURCE_SHA}
            verifier.write_evidence(evidence, manifest, root, source, {}, {})
            document = json.loads(evidence.read_text(encoding="utf-8"))
            self.assertEqual(document["source"], source)

    def test_release_runbook_is_blackcoin_specific_and_covers_immutable_rollback(self):
        root = TOOLS.parent.parent
        runbook = (root / "doc" / "release-process.md").read_text(encoding="utf-8")
        forbidden = (
            "bitcoin-core/guix.sigs",
            "bitcoin-detached-sigs",
            "guix-codesign",
            "bitcoincore.org/bin",
        )
        for stale_reference in forbidden:
            with self.subTest(stale_reference=stale_reference):
                self.assertNotIn(stale_reference, runbook.lower())

        required = (
            "initially unpublished",
            "optional public alpha prerelease",
            "`v30.1.1-alpha1`",
            "get /repos/blackcoin-dev/blackcoin/immutable-releases",
            "`enabled=true`",
            "github `prerelease` is true and `latest` remains false",
            "`signed=false`, `notarized=false`",
            "never be marked latest",
            "annotated unsigned `v30.1.1` tag",
            "production-release",
            "third-party review",
            "not a required completion item",
            "unsigned `sha256sums.txt`",
            "spdx sbom",
            "in-toto provenance",
            "release rollback and revocation",
            "never delete,",
            "or recreate the `v30.1.1` tag",
            "publisher-unsigned authorization",
        )
        lowered = runbook.lower()
        for release_control in required:
            with self.subTest(release_control=release_control):
                self.assertIn(release_control, lowered)
        self.assertNotIn("require an independent human reviewer", lowered)
        self.assertNotIn("independent reviewer has not approved", lowered)
        self.assertNotIn("an alpha is an unpublished", lowered)
        self.assertNotIn("do not upload an alpha to a production release page", lowered)

    def test_every_third_party_workflow_action_is_commit_pinned(self):
        workflows = TOOLS.parent.parent / ".github" / "workflows"
        action = re.compile(r"^\s*uses:\s*([^\s#]+)")
        immutable = re.compile(r"^[^/@\s]+/[^@\s]+@[0-9a-f]{40}$")
        for workflow in sorted(workflows.glob("*.yml")):
            for line_number, line in enumerate(
                workflow.read_text(encoding="utf-8").splitlines(), start=1
            ):
                match = action.match(line)
                if match is None or match.group(1).startswith("./"):
                    continue
                with self.subTest(workflow=workflow.name, line=line_number):
                    self.assertRegex(match.group(1), immutable)

    def test_live_mainnet_evidence_is_optional_and_source_bound(self):
        root = TOOLS.parent.parent
        shadow = (
            root / ".github" / "workflows" / "shadow-resource-production.yml"
        ).read_text(encoding="utf-8")
        witness = (
            root / ".github" / "workflows" / "quantum-witness-inventory.yml"
        ).read_text(encoding="utf-8")
        release = (
            root / ".github" / "workflows" / "build.yml"
        ).read_text(encoding="utf-8")

        # Optional live-evidence runs remain fail-closed and cannot attest a
        # candidate other than the exact source used by their workflow code.
        for workflow in (shadow, witness):
            self.assertIn("ref: ${{ inputs.target_sha }}", workflow)
            self.assertIn(
                'test "$(git rev-parse HEAD)" = "$TARGET_SHA"', workflow
            )
            self.assertIn('test "$GITHUB_WORKFLOW_SHA" = "$TARGET_SHA"', workflow)
            self.assertIn("environment: production-resource-evidence", workflow)
            self.assertIn(
                "runs-on: [self-hosted, linux, x64, blackcoin-shadow-resource]",
                workflow,
            )

        # Publication is deliberately independent of missing runners, capture
        # paths, immature observation windows, and absent live artifacts.
        for forbidden in (
            "quantum-shadow-production-resources-$TARGET_SHA",
            "quantum-witness-mainnet-inventory-$TARGET_SHA",
            "SHADOW_PRODUCTION_DIR",
            "WITNESS_INVENTORY_DIR",
            "verify_shadow_resource_production_evidence.py",
            "verify_quantum_witness_inventory_evidence.py",
            "Blackcoin-$VERSION-shadow-resource-live.json",
            "Blackcoin-$VERSION-quantum-witness-authorization.json",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, release)

    def test_mixed_version_command_runner_executes_all_commands(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            marker = root / "noncaptured-command-ran"
            self.assertIsNone(
                builder.run(
                    [
                        sys.executable,
                        "-c",
                        "from pathlib import Path; "
                        "Path('noncaptured-command-ran').touch()",
                    ],
                    cwd=root,
                )
            )
            self.assertTrue(marker.is_file())
            self.assertEqual(
                builder.run(
                    [sys.executable, "-c", "print('captured-command-ran')"],
                    cwd=root,
                    capture=True,
                ).strip(),
                "captured-command-ran",
            )
            with self.assertRaises(subprocess.CalledProcessError):
                builder.run(
                    [sys.executable, "-c", "raise SystemExit(9)"],
                    cwd=root,
                )

    def test_mixed_version_manifest_requires_explicit_safe_identity_contracts(self):
        builder = load_mixed_version_module("build_previous_releases")
        manifest_path = MIXED_VERSION_TOOLS / "sources.json"
        manifest = builder.load_manifest(manifest_path)
        contracts = {
            source["version"]: source["identity_contract"]
            for source in manifest["sources"]
        }
        self.assertEqual(
            contracts["v30.1.4"], builder.CLEAN_SOURCE_COMMIT_CONTRACT
        )

        def rejected(mutator, message):
            document = copy.deepcopy(manifest)
            mutator(document)
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "sources.json"
                path.write_text(json.dumps(document), encoding="utf8")
                with self.assertRaisesRegex(ValueError, message):
                    builder.load_manifest(path)

        rejected(
            lambda document: document["sources"][0].pop("identity_contract"),
            "missing.*identity_contract",
        )
        rejected(
            lambda document: document["sources"][0].update(
                identity_contract="trust-me-v1"
            ),
            "unsupported identity contract",
        )
        rejected(
            lambda document: document["sources"][1].update(
                install_dir=document["sources"][0]["install_dir"]
            ),
            "duplicate install directory",
        )
        rejected(
            lambda document: document["sources"][0].update(source_daemon="."),
            "unsafe source_daemon",
        )
        rejected(
            lambda document: document["sources"][0].update(install_dir="../escape"),
            "unsafe install directory",
        )
        rejected(
            lambda document: document["sources"][0].update(commit=[]),
            "non-string field",
        )
        rejected(
            lambda document: document.update(sources=["not-an-object"]),
            "entries must be objects",
        )

    def test_mixed_version_source_selection_is_exact_unique_and_manifest_ordered(self):
        builder = load_mixed_version_module("build_previous_releases")
        manifest = builder.load_manifest(MIXED_VERSION_TOOLS / "sources.json")
        all_versions = [source["version"] for source in manifest["sources"]]

        contract, requested, selected = builder.select_manifest_sources(
            manifest["sources"]
        )
        self.assertEqual(contract, builder.COMPLETE_SELECTION_CONTRACT)
        self.assertEqual(requested, all_versions)
        self.assertEqual([source["version"] for source in selected], all_versions)

        contract, requested, selected = builder.select_manifest_sources(
            manifest["sources"], ["v30.1.4", "v26.2.0"]
        )
        self.assertEqual(contract, builder.SUBSET_SELECTION_CONTRACT)
        self.assertEqual(requested, ["v26.2.0", "v30.1.4"])
        self.assertEqual([source["version"] for source in selected], requested)

        for hostile, message in (
            (["v30.1.4", "v30.1.4"], "duplicate versions"),
            (["v30.1.5.1"], "unknown mixed-version"),
            ([], "non-empty version list"),
        ):
            with self.subTest(hostile=hostile), self.assertRaisesRegex(
                ValueError, message
            ):
                builder.select_manifest_sources(manifest["sources"], hostile)

    def test_mixed_version_builder_defaults_to_all_and_limits_explicit_subset(self):
        builder = load_mixed_version_module("build_previous_releases")
        manifest = builder.load_manifest(MIXED_VERSION_TOOLS / "sources.json")
        all_versions = [source["version"] for source in manifest["sources"]]

        def built_item(source, *, host, **_kwargs):
            return {
                **builder.provenance_source_metadata(source),
                "host": host,
                "origin": "source-build",
                "identity_verified": True,
                "source_checkout_clean": True,
                "binaries": {},
                "reported_versions": {},
            }

        cases = (
            ([], builder.COMPLETE_SELECTION_CONTRACT, all_versions),
            (
                ["--version", "v30.1.4"],
                builder.SUBSET_SELECTION_CONTRACT,
                ["v30.1.4"],
            ),
        )
        for arguments, expected_contract, expected_versions in cases:
            with self.subTest(arguments=arguments), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                output = root / "output"
                build_root = root / "build"
                argv = [
                    "build_previous_releases.py",
                    "--output", str(output),
                    "--build-root", str(build_root),
                    "--host", "test-host",
                    *arguments,
                ]
                observed = []
                with mock.patch.object(sys, "argv", argv), \
                     mock.patch.object(
                         builder, "remote_objects",
                         side_effect=lambda source: observed.append(source["version"]),
                     ), \
                     mock.patch.object(
                         builder, "cached_provenance_is_reusable", return_value=False,
                     ), \
                     mock.patch.object(
                         builder, "download_exact_release", side_effect=built_item,
                     ), \
                     mock.patch("builtins.print"):
                    self.assertEqual(builder.main(), 0)
                document = json.loads(
                    (output / "provenance.json").read_text(encoding="utf8")
                )
                self.assertEqual(observed, expected_versions)
                self.assertEqual(document["selection_contract"], expected_contract)
                self.assertEqual(document["requested_versions"], expected_versions)
                self.assertEqual(document["built_versions"], expected_versions)
                self.assertEqual(
                    [item["version"] for item in document["sources"]],
                    expected_versions,
                )
                self.assertEqual(
                    document["manifest_sha256"],
                    builder.file_sha256(MIXED_VERSION_TOOLS / "sources.json"),
                )

    def test_mixed_version_retained_build_resumes_only_failed_phase_and_relinks(self):
        builder = load_mixed_version_module("build_previous_releases")
        source = builder.load_manifest(MIXED_VERSION_TOOLS / "sources.json")["sources"][-1]
        for failure in ("compile", "binary-identity"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                output, build_root = root / "output", root / "build"
                source_dir = build_root / source["install_dir"]
                commands, links, identities = [], [], []
                failed = False

                def clone(_source, destination):
                    (destination / "src").mkdir(parents=True)

                def run(command, **kwargs):
                    nonlocal failed
                    command = [str(part) for part in command]
                    commands.append(command)
                    if command[0].endswith("genbuild.sh"):
                        Path(command[1]).write_text(
                            f'#define BUILD_SOURCE_COMMIT "{source["commit"]}"\n'
                            '#define BUILD_SOURCE_DIRTY 0\n', encoding="utf8")
                    if command[:1] == ["make"] and "src" in command:
                        links.append(command)
                        object_path = source_dir / "src" / "successful.o"
                        if len(links) == 1:
                            object_path.write_bytes(b"successful object retained")
                        self.assertEqual(object_path.read_bytes(), b"successful object retained")
                        for name in (source["source_daemon"], source["source_cli"]):
                            binary = source_dir / "src" / name
                            self.assertFalse(binary.exists(), "resume must force fresh binary links")
                            binary.write_bytes(b"fresh binary")
                        if failure == "compile" and not failed:
                            failed = True
                            raise subprocess.CalledProcessError(2, command)

                def identity(binary, _source, **kwargs):
                    nonlocal failed
                    identities.append(binary.name)
                    self.assertEqual(binary.read_bytes(), b"fresh binary")
                    if failure == "binary-identity" and not failed:
                        failed = True
                        raise RuntimeError("identity check failed")
                    return "verified banner"

                argv = ["builder", "--output", str(output), "--build-root", str(build_root),
                        "--host", "test-host", "--version", source["version"]]
                with mock.patch.object(builder, "remote_objects"), \
                     mock.patch.object(builder, "retained_build_inputs", return_value={"pinned": True}), \
                     mock.patch.object(builder, "clone_exact_source", side_effect=clone) as cloning, \
                     mock.patch.object(builder, "verify_source_checkout"), \
                     mock.patch.object(builder, "source_version", return_value=source["version"]), \
                     mock.patch.object(builder, "run", side_effect=run), \
                     mock.patch.object(builder, "verified_binary_version", side_effect=identity), \
                     mock.patch("builtins.print") as printed:
                    with mock.patch.object(sys, "argv", argv + ["--preserve-build"]), \
                         self.assertRaises((RuntimeError, subprocess.CalledProcessError)):
                        builder.main()
                    self.assertFalse(output.exists())
                    self.assertTrue((source_dir / "src" / "successful.o").is_file())
                    digests = [call.args[0].split(": ", 1)[1] for call in printed.call_args_list
                               if call.args and str(call.args[0]).startswith("Retained build checkpoint SHA256:")]
                    self.assertEqual(len(digests), 1)
                    checkpoint = builder.read_build_checkpoint(build_root, digests[0])
                    self.assertEqual(checkpoint["next_phase"], 5 if failure == "compile" else 6)
                    with mock.patch.object(sys, "argv", argv + ["--resume-build", digests[0]]):
                        self.assertEqual(builder.main(), 0)
                    cloning.assert_called_once()
                self.assertEqual(len(links), 2)
                self.assertEqual(sum("depends" in command for command in commands), 1)
                self.assertEqual(sum(command[0] == "./autogen.sh" for command in commands), 1)
                self.assertEqual(sum(command[0] == "./configure" for command in commands), 1)
                self.assertEqual(identities[-2:], list(builder.BINARIES))
                self.assertFalse((build_root / builder.CHECKPOINT_NAME).exists())
                provenance = json.loads((output / "provenance.json").read_text(encoding="utf8"))
                self.assertEqual(provenance["built_versions"], [source["version"]])
                self.assertTrue(provenance["sources"][0]["identity_verified"])
                for binary in builder.BINARIES:
                    self.assertEqual(provenance["sources"][0]["binaries"][binary],
                                     builder.file_sha256(output / source["install_dir"] / "bin" / binary))

    def test_mixed_version_retained_checkpoint_rejects_artifact_or_metadata_tampering(self):
        builder = load_mixed_version_module("build_previous_releases")
        for mutation in ("bytes", "mode", "name", "outside-link", "forged-checkpoint"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                workspace = root / "build"
                workspace.mkdir()
                artifact = workspace / "object.o"
                artifact.write_bytes(b"original")
                with mock.patch("builtins.print"):
                    digest = builder.write_build_checkpoint(workspace, {"exact": "inputs"}, 5)
                self.assertEqual(builder.read_build_checkpoint(workspace, digest)["next_phase"], 5)
                if mutation == "bytes":
                    artifact.write_bytes(b"changed")
                elif mutation == "mode":
                    artifact.chmod(0o700)
                elif mutation == "name":
                    artifact.rename(workspace / "renamed.o")
                elif mutation == "outside-link":
                    (workspace / "link").symlink_to(root)
                else:
                    artifact.write_bytes(b"changed")
                    with mock.patch("builtins.print"):
                        builder.write_build_checkpoint(workspace, {"exact": "inputs"}, 5)
                with self.assertRaisesRegex(RuntimeError, "changed|escaping symlink|digest mismatch"):
                    builder.read_build_checkpoint(workspace, digest)

    def test_mixed_version_retained_build_rejects_input_drift_before_execution(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = root / "build"
            workspace.mkdir()
            inputs = {key: "original" for key in (
                "source", "manifest_sha256", "builder_sha256", "host", "tools", "sdk",
                "environment_sha256", "build_root", "output_dir")}
            with mock.patch("builtins.print"):
                digest = builder.write_build_checkpoint(workspace, inputs, 5)
            argv = ["builder", "--output", str(root / "output"), "--build-root", str(workspace),
                    "--version", "v30.1.4", "--resume-build", digest]
            for key in inputs:
                changed = {**inputs, key: "changed"}
                with self.subTest(key=key), mock.patch.object(sys, "argv", argv), \
                     mock.patch.object(builder, "retained_build_inputs", return_value=changed), \
                     mock.patch.object(builder, "remote_objects") as remote, \
                     mock.patch.object(builder, "build_source_retained") as build:
                    with self.assertRaisesRegex(RuntimeError, "inputs/toolchain changed"):
                        builder.main()
                    remote.assert_not_called()
                    build.assert_not_called()

    def test_mixed_version_retained_inputs_bind_tools_sdk_and_environment(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            compiler, xcrun, sdk = root / "compiler", root / "xcrun", root / "sdk"
            compiler.write_bytes(b"compiler original")
            xcrun.write_bytes(b"sdk selector")
            sdk.mkdir()
            settings = sdk / "SDKSettings.json"
            settings.write_bytes(b"sdk identity")
            environment = {"PATH": str(root), "CXX": "c++", "CXXFLAGS": "-O2"}

            def which(command, **_kwargs):
                return {"cc": str(compiler), "c++": str(compiler), "xcrun": str(xcrun)}.get(command)

            def run(command, **_kwargs):
                return str(sdk if "--show-sdk-path" in command else compiler)

            def inputs():
                return builder.retained_build_inputs(
                    {"commit": SOURCE_SHA}, manifest_digest="a" * 64,
                    build_root=root / "build", output_dir=root / "output",
                    host="test-host", environment=environment)

            with mock.patch.object(builder.shutil, "which", side_effect=which), \
                 mock.patch.object(builder, "run", side_effect=run), \
                 mock.patch.object(builder.subprocess, "run", return_value=
                                   subprocess.CompletedProcess([], 0, "version 1", "")) as version:
                original = inputs()
                self.assertEqual(version.call_count, 2, "fingerprint each resolved executable only once")
                self.assertEqual(original["tools"]["cc"], original["tools"]["xcrun:clang"])
                compiler.write_bytes(b"compiler replacement")
                self.assertNotEqual(inputs()["tools"], original["tools"])
                settings.write_bytes(b"sdk replacement")
                self.assertNotEqual(inputs()["sdk"], original["sdk"])
                environment["CXXFLAGS"] = "-O0"
                self.assertNotEqual(inputs()["environment_sha256"], original["environment_sha256"])
                self.assertNotIn("environment", original)
            with mock.patch.dict(os.environ, {"MAKEFLAGS": "-f hostile.mk", "CXXFLAGS": "-O2"}):
                filtered = builder.retained_build_environment()
                self.assertNotIn("MAKEFLAGS", filtered)
                self.assertEqual(filtered["CXXFLAGS"], "-O2")
                self.assertEqual(filtered["LC_ALL"], "C")

    def test_mixed_version_retained_build_requires_single_source_and_exclusive_workspace(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = root / "build"
            argv = ["builder", "--output", str(root / "output"), "--build-root", str(workspace),
                    "--preserve-build"]
            with mock.patch.object(sys, "argv", argv), mock.patch("sys.stderr"), \
                 mock.patch.object(builder, "retained_build_inputs") as inputs:
                with self.assertRaises(SystemExit):
                    builder.main()
                inputs.assert_not_called()
            with builder.retained_build_lock(workspace):
                with self.assertRaisesRegex(RuntimeError, "already in use"):
                    with builder.retained_build_lock(workspace):
                        self.fail("second builder must not enter an active workspace")
            (workspace / "untrusted.o").write_bytes(b"untrusted")
            with mock.patch.object(sys, "argv", argv + ["--version", "v30.1.4"]), \
                 mock.patch("sys.stderr"), mock.patch.object(builder, "retained_build_inputs") as inputs:
                with self.assertRaises(SystemExit):
                    builder.main()
                inputs.assert_not_called()

    def test_mixed_version_subset_provenance_is_exact_and_complete_is_shareable(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"
            scratch = root / "scratch"
            scratch.mkdir()
            sources = []
            items = {}
            for ordinal, version in enumerate(("v30.1.0", "v30.1.4"), start=1):
                install_dir = version
                source = {
                    "version": version,
                    "product": "Blackcoin",
                    "install_dir": install_dir,
                    "repository": "https://example.invalid/Blackcoin.git",
                    "source_ref": f"refs/tags/{version}",
                    "ref_object": str(ordinal) * 40,
                    "commit": str(ordinal) * 40,
                    "tag_kind": "lightweight",
                    "source_daemon": "blackcoind",
                    "source_cli": "blackcoin-cli",
                    "identity_contract": builder.VERSION_BANNER_CONTRACT,
                }
                sources.append(source)
                bin_dir = output / install_dir / "bin"
                bin_dir.mkdir(parents=True)
                normalized = version.removeprefix("v")
                banners = {
                    "blackcoind": f"Blackcoin version v{normalized}",
                    "blackcoin-cli": f"Blackcoin RPC client version v{normalized}",
                }
                for binary, banner in banners.items():
                    path = bin_dir / binary
                    path.write_text(
                        "#!/bin/sh\nprintf '%s\\n' " + repr(banner) + "\n",
                        encoding="utf8",
                    )
                    path.chmod(0o755)
                items[version] = {
                    **builder.provenance_source_metadata(source),
                    "host": "test-host",
                    "origin": "source-build",
                    "identity_verified": True,
                    "source_checkout_clean": True,
                    "binaries": {
                        binary: builder.file_sha256(bin_dir / binary)
                        for binary in builder.BINARIES
                    },
                    "reported_versions": banners,
                }

            manifest_digest = "5" * 64

            def provenance(contract, versions):
                return {
                    "schema": 1,
                    "contract": builder.PROVENANCE_CONTRACT,
                    "host": "test-host",
                    "manifest_sha256": manifest_digest,
                    "selection_contract": contract,
                    "requested_versions": list(versions),
                    "built_versions": list(versions),
                    "sources": [copy.deepcopy(items[version]) for version in versions],
                }

            def validate(document, required):
                (output / "provenance.json").write_text(
                    json.dumps(document), encoding="utf8"
                )
                return builder.cached_provenance_is_valid(
                    output_dir=output,
                    manifest_digest=manifest_digest,
                    sources=sources,
                    required_versions=required,
                    host="test-host",
                    scratch_root=scratch,
                )

            subset = provenance(
                builder.SUBSET_SELECTION_CONTRACT, ["v30.1.4"]
            )
            self.assertTrue(validate(subset, ["v30.1.4"]))
            self.assertFalse(validate(subset, ["v30.1.0"]))

            complete = provenance(
                builder.COMPLETE_SELECTION_CONTRACT,
                ["v30.1.0", "v30.1.4"],
            )
            self.assertTrue(validate(complete, ["v30.1.4"]))

            hostile_documents = []
            hostile = copy.deepcopy(subset)
            hostile["built_versions"] = []
            hostile_documents.append(hostile)
            hostile = copy.deepcopy(subset)
            hostile["requested_versions"].append("v30.1.4")
            hostile_documents.append(hostile)
            hostile = copy.deepcopy(subset)
            hostile["sources"].append(copy.deepcopy(items["v30.1.0"]))
            hostile_documents.append(hostile)
            hostile = copy.deepcopy(subset)
            hostile["sources"][0]["commit"] = "9" * 40
            hostile_documents.append(hostile)
            hostile = copy.deepcopy(complete)
            hostile["sources"].pop()
            hostile_documents.append(hostile)
            hostile = copy.deepcopy(complete)
            hostile["selection_contract"] = builder.SUBSET_SELECTION_CONTRACT
            hostile_documents.append(hostile)
            for index, hostile in enumerate(hostile_documents):
                with self.subTest(index=index):
                    self.assertFalse(validate(hostile, ["v30.1.4"]))

    def test_mixed_version_clean_source_contract_rejects_dirty_or_ambiguous_output(self):
        builder = load_mixed_version_module("build_previous_releases")
        source_commit = "1" * 40
        cases = (
            ("Source commit: " + source_commit, True),
            ("Source commit: " + source_commit + " (dirty)", False),
            ("Source commit: " + "2" * 40, False),
            ("", False),
            (
                "Source commit: " + source_commit + "\nSource commit: " + source_commit,
                False,
            ),
        )
        for role, banner in (
            ("blackcoind", "Blackcoin version v30.1.4"),
            ("blackcoin-cli", "Blackcoin RPC client version v30.1.4"),
        ):
            for source_line, accepted in cases:
                with self.subTest(role=role, source_line=source_line), \
                     tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    binary = root / role
                    lines = banner + ("\n" + source_line if source_line else "")
                    binary.write_text(
                        "#!/usr/bin/env python3\nprint(" + repr(lines) + ")\n",
                        encoding="utf8",
                    )
                    binary.chmod(0o755)
                    call = lambda: builder.verified_reported_version(
                        binary,
                        "v30.1.4",
                        expected_product="Blackcoin",
                        scratch_root=root,
                        identity_contract=builder.CLEAN_SOURCE_COMMIT_CONTRACT,
                        expected_source_commit=source_commit,
                    )
                    if accepted:
                        self.assertEqual(call(), banner)
                    else:
                        with self.assertRaisesRegex(
                            RuntimeError, "unexpected source identity"
                        ):
                            call()

    def test_mixed_version_clone_is_atomic_clean_and_requires_absent_destination(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _working, remote, pinned, _descendant = self.make_mixed_version_remote(root)
            destination = root / "build" / "v28.4"
            source = {"repository": str(remote), "commit": pinned}
            builder.clone_exact_source(source, destination)
            self.assertTrue(destination.is_dir())
            self.assertEqual(
                subprocess.check_output(
                    ["git", "-C", destination, "rev-parse", "HEAD"], text=True
                ).strip(),
                pinned,
            )
            builder.verify_source_checkout(
                destination, pinned, require_untracked_clean=True
            )
            marker = destination / "must-survive"
            marker.write_text("preserve\n", encoding="utf8")
            with self.assertRaisesRegex(RuntimeError, "existing path"):
                builder.clone_exact_source(source, destination)
            self.assertEqual(marker.read_text(encoding="utf8"), "preserve\n")
            with self.assertRaisesRegex(RuntimeError, "not clean"):
                builder.verify_source_checkout(
                    destination, pinned, require_untracked_clean=True
                )

    def test_mixed_version_frozen_header_is_bound_to_clean_exact_commit(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "source"
            (root / "share").mkdir(parents=True)
            shutil_script = TOOLS.parent.parent / "share" / "genbuild.sh"
            (root / "share" / "genbuild.sh").write_bytes(shutil_script.read_bytes())
            (root / "share" / "genbuild.sh").chmod(0o755)
            (root / "tracked.txt").write_text("clean\n", encoding="utf8")
            subprocess.run(["git", "init", "-q", root], check=True)
            subprocess.run(
                ["git", "-C", root, "config", "user.name", "Blackcoin-Dev"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", root, "config", "user.email", "dev@example.invalid"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", root, "add", "share/genbuild.sh", "tracked.txt"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", root, "commit", "-q", "-m", "source"], check=True
            )
            commit = subprocess.check_output(
                ["git", "-C", root, "rev-parse", "HEAD"], text=True
            ).strip()
            source = {
                "commit": commit,
                "identity_contract": builder.CLEAN_SOURCE_COMMIT_CONTRACT,
            }
            environment = builder.frozen_build_environment(source, root)
            self.assertEqual(
                environment["BITCOIN_GENBUILD_FROZEN_SOURCE_COMMIT"], commit
            )
            header = (root / "src" / "obj" / "build.h").read_text(encoding="utf8")
            self.assertIn(f'#define BUILD_SOURCE_COMMIT "{commit}"', header)
            self.assertIn("#define BUILD_SOURCE_DIRTY 0", header)

            (root / "tracked.txt").write_text("dirty\n", encoding="utf8")
            with self.assertRaisesRegex(RuntimeError, "not clean|exact clean source"):
                builder.frozen_build_environment(source, root)

    def test_mixed_version_cache_revalidates_host_contract_cleanliness_and_runtime(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"
            scratch = root / "scratch"
            bin_dir = output / "v30.1.4" / "bin"
            bin_dir.mkdir(parents=True)
            scratch.mkdir()
            commit = "3" * 40
            source = {
                "version": "v30.1.4",
                "product": "Blackcoin",
                "install_dir": "v30.1.4",
                "repository": "https://example.invalid/Blackcoin.git",
                "source_ref": "refs/tags/v30.1.4",
                "ref_object": "4" * 40,
                "commit": commit,
                "tag_kind": "annotated",
                "source_daemon": "blackcoind",
                "source_cli": "blackcoin-cli",
                "identity_contract": builder.CLEAN_SOURCE_COMMIT_CONTRACT,
            }
            banners = {
                "blackcoind": "Blackcoin version v30.1.4",
                "blackcoin-cli": "Blackcoin RPC client version v30.1.4",
            }

            def write_binary(name, source_line):
                path = bin_dir / name
                path.write_text(
                    "#!/bin/sh\nprintf '%s\\n' "
                    + repr(banners[name])
                    + " "
                    + repr(source_line)
                    + "\n",
                    encoding="utf8",
                )
                path.chmod(0o755)

            exact_line = f"Source commit: {commit}"
            for name in builder.BINARIES:
                write_binary(name, exact_line)
            manifest_digest = "5" * 64

            def provenance():
                return {
                    "schema": 1,
                    "contract": builder.PROVENANCE_CONTRACT,
                    "host": "test-host",
                    "manifest_sha256": manifest_digest,
                    "selection_contract": builder.COMPLETE_SELECTION_CONTRACT,
                    "requested_versions": [source["version"]],
                    "built_versions": [source["version"]],
                    "sources": [{
                        **{
                            key: source[key]
                            for key in (
                                "version", "product", "install_dir", "repository",
                                "source_ref", "ref_object", "commit", "tag_kind",
                                "source_daemon", "source_cli", "identity_contract",
                            )
                        },
                        "host": "test-host",
                        "origin": "source-build",
                        "identity_verified": True,
                        "source_checkout_clean": True,
                        "binaries": {
                            name: builder.file_sha256(bin_dir / name)
                            for name in builder.BINARIES
                        },
                        "reported_versions": banners,
                    }],
                }

            def write_provenance(document):
                (output / "provenance.json").write_text(
                    json.dumps(document), encoding="utf8"
                )

            valid = provenance()
            write_provenance(valid)
            arguments = dict(
                output_dir=output,
                manifest_digest=manifest_digest,
                sources=[source],
                host="test-host",
                scratch_root=scratch,
            )
            self.assertTrue(builder.cached_provenance_is_valid(**arguments))

            for field, value in (
                ("host", "wrong-host"),
                ("contract", "weak-contract"),
            ):
                hostile = copy.deepcopy(valid)
                hostile[field] = value
                write_provenance(hostile)
                self.assertFalse(builder.cached_provenance_is_valid(**arguments))

            hostile = copy.deepcopy(valid)
            hostile["sources"][0]["source_checkout_clean"] = False
            write_provenance(hostile)
            self.assertFalse(builder.cached_provenance_is_valid(**arguments))

            for malformed in ([], {"schema": 1, "sources": [{"version": []}]}):
                write_provenance(malformed)
                self.assertFalse(builder.cached_provenance_is_valid(**arguments))

            write_binary("blackcoind", exact_line + " (dirty)")
            hostile = provenance()
            write_provenance(hostile)
            self.assertFalse(builder.cached_provenance_is_valid(**arguments))

            outside = root / "outside-blackcoind"
            write_binary("blackcoind", exact_line)
            (bin_dir / "blackcoind").replace(outside)
            (bin_dir / "blackcoind").symlink_to(outside)
            hostile = provenance()
            hostile["sources"][0]["binaries"]["blackcoind"] = (
                builder.file_sha256(outside)
            )
            write_provenance(hostile)
            self.assertFalse(builder.cached_provenance_is_valid(**arguments))

    def test_mixed_version_release_asset_cache_requires_pinned_member_hashes(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"
            scratch = root / "scratch"
            bin_dir = output / "v26.2" / "bin"
            bin_dir.mkdir(parents=True)
            scratch.mkdir()
            banners = {
                "blackcoind": "Blackcoin More version v26.2.0",
                "blackcoin-cli": "Blackcoin More RPC client version v26.2.0",
            }
            for binary, banner in banners.items():
                path = bin_dir / binary
                path.write_text(
                    "#!/bin/sh\nprintf '%s\\n' " + repr(banner) + "\n",
                    encoding="utf8",
                )
                path.chmod(0o755)
            actual_hashes = {
                binary: builder.file_sha256(bin_dir / binary)
                for binary in builder.BINARIES
            }
            source = {
                "version": "v26.2.0",
                "product": "Blackcoin More",
                "install_dir": "v26.2",
                "repository": "https://example.invalid/blackcoin-more.git",
                "source_ref": "refs/tags/v26.2.0",
                "ref_object": "1" * 40,
                "commit": "1" * 40,
                "tag_kind": "lightweight",
                "source_daemon": "blackmored",
                "source_cli": "blackmore-cli",
                "identity_contract": builder.VERSION_BANNER_CONTRACT,
                "release_asset": {
                    "host": "test-host",
                    "url": "https://example.invalid/v26.2.0.tar.gz",
                    "sha256": "2" * 64,
                    "daemon_member": "release/blackmored",
                    "daemon_sha256": "3" * 64,
                    "cli_member": "release/blackmore-cli",
                    "cli_sha256": "4" * 64,
                },
            }
            manifest_digest = "5" * 64
            provenance = {
                "schema": 1,
                "contract": builder.PROVENANCE_CONTRACT,
                "host": "test-host",
                "manifest_sha256": manifest_digest,
                "selection_contract": builder.COMPLETE_SELECTION_CONTRACT,
                "requested_versions": [source["version"]],
                "built_versions": [source["version"]],
                "sources": [{
                    **{
                        key: source[key]
                        for key in (
                            "version", "product", "install_dir", "repository",
                            "source_ref", "ref_object", "commit", "tag_kind",
                            "source_daemon", "source_cli", "identity_contract",
                        )
                    },
                    "host": "test-host",
                    "origin": "digest-pinned-release-asset",
                    "release_asset_url": source["release_asset"]["url"],
                    "release_asset_sha256": source["release_asset"]["sha256"],
                    "identity_verified": True,
                    "binaries": actual_hashes,
                    "reported_versions": banners,
                }],
            }
            (output / "provenance.json").write_text(
                json.dumps(provenance), encoding="utf8"
            )
            self.assertFalse(builder.cached_provenance_is_valid(
                output_dir=output,
                manifest_digest=manifest_digest,
                sources=[source],
                host="test-host",
                scratch_root=scratch,
            ))

            source["release_asset"]["daemon_sha256"] = actual_hashes["blackcoind"]
            source["release_asset"]["cli_sha256"] = actual_hashes["blackcoin-cli"]
            validation_arguments = dict(
                output_dir=output,
                manifest_digest=manifest_digest,
                sources=[source],
                host="test-host",
                scratch_root=scratch,
            )
            self.assertTrue(builder.cached_provenance_is_valid(
                **validation_arguments
            ))
            self.assertTrue(builder.cached_provenance_is_reusable(
                **validation_arguments
            ))

            downgraded = copy.deepcopy(provenance)
            downgraded["sources"][0]["origin"] = "source-build"
            downgraded["sources"][0]["source_checkout_clean"] = True
            downgraded["sources"][0].pop("release_asset_url")
            downgraded["sources"][0].pop("release_asset_sha256")
            (output / "provenance.json").write_text(
                json.dumps(downgraded), encoding="utf8"
            )
            self.assertFalse(builder.cached_provenance_is_valid(
                output_dir=output,
                manifest_digest=manifest_digest,
                sources=[source],
                host="test-host",
                scratch_root=scratch,
            ))

    def test_mixed_version_source_build_cache_is_rejected_before_execution(self):
        builder = load_mixed_version_module("build_previous_releases")
        source = {
            "version": "v30.1.4",
            "product": "Blackcoin",
            "install_dir": "v30.1.4",
            "repository": "https://example.invalid/Blackcoin.git",
            "source_ref": "refs/tags/v30.1.4",
            "ref_object": "4" * 40,
            "commit": "3" * 40,
            "tag_kind": "annotated",
            "identity_contract": builder.CLEAN_SOURCE_COMMIT_CONTRACT,
        }
        with mock.patch.object(
            builder,
            "cached_provenance_is_valid",
            side_effect=AssertionError("cached binary validation executed"),
        ):
            self.assertFalse(builder.cached_provenance_is_reusable(
                Path("/untrusted/cache"),
                "5" * 64,
                [source],
                host="test-host",
                scratch_root=Path("/unused/scratch"),
            ))

    def test_mixed_version_safe_child_rejects_escape_and_symlink_escape(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            outside = Path(temporary) / "outside"
            root.mkdir()
            outside.mkdir()
            with self.assertRaisesRegex(RuntimeError, "outside workspace"):
                builder.safe_child(root, "../outside/payload")
            (root / "link").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(RuntimeError, "outside workspace"):
                builder.safe_child(root, "link/payload")

    def test_mixed_version_cleanup_roots_cannot_cover_tracked_or_git_content(self):
        builder = load_mixed_version_module("build_previous_releases")
        repository = TOOLS.parent.parent
        with self.assertRaisesRegex(RuntimeError, "tracked repository files"):
            builder.reject_tracked_destructive_root(repository / "src", repository)
        with self.assertRaisesRegex(RuntimeError, "repository metadata"):
            builder.reject_tracked_destructive_root(repository / ".git", repository)
        builder.reject_tracked_destructive_root(
            repository / ".ci" / "previous-releases", repository
        )

        # APFS commonly resolves these alternate-case spellings to the same
        # objects while pathlib preserves the caller's case. The guards must
        # remain safe on both case-insensitive and case-sensitive hosts, and
        # this test never invokes recursive cleanup.
        alternate_home = Path(str(Path.home()).swapcase())
        self.assertIsNotNone(
            builder.filesystem_relative_path(Path.home(), alternate_home)
        )
        alternate_repository = repository.with_name(repository.name.swapcase())
        self.assertIsNotNone(
            builder.filesystem_relative_path(repository, alternate_repository)
        )
        with self.assertRaisesRegex(RuntimeError, "tracked repository files"):
            builder.reject_tracked_destructive_root(
                alternate_repository / "SRC", repository
            )
        with self.assertRaisesRegex(RuntimeError, "repository metadata"):
            builder.reject_tracked_destructive_root(
                alternate_repository / ".GIT", repository
            )

        with tempfile.TemporaryDirectory() as temporary:
            previous_cwd = Path.cwd()
            try:
                os.chdir(temporary)
                with self.assertRaisesRegex(
                    RuntimeError, "tracked repository files"
                ):
                    builder.reject_tracked_destructive_root(
                        repository / "src", repository
                    )
            finally:
                os.chdir(previous_cwd)

    def make_mixed_version_remote(self, directory):
        working = directory / "working"
        remote = directory / "remote.git"
        subprocess.run(["git", "init", "-q", working], check=True)
        subprocess.run(
            ["git", "-C", working, "config", "user.name", "Blackcoin-Dev"],
            check=True,
        )
        subprocess.run(
            [
                "git", "-C", working, "config", "user.email",
                "298119138+Blackcoin-Dev@users.noreply.github.com",
            ],
            check=True,
        )
        subprocess.run(["git", "-C", working, "checkout", "-q", "-b", "28.x"], check=True)
        tracked = working / "tracked.txt"
        tracked.write_text("pinned\n", encoding="utf-8")
        subprocess.run(["git", "-C", working, "add", "tracked.txt"], check=True)
        subprocess.run(["git", "-C", working, "commit", "-q", "-m", "pinned"], check=True)
        pinned = subprocess.check_output(
            ["git", "-C", working, "rev-parse", "HEAD"], text=True,
        ).strip()
        tracked.write_text("descendant\n", encoding="utf-8")
        subprocess.run(["git", "-C", working, "commit", "-q", "-am", "descendant"], check=True)
        descendant = subprocess.check_output(
            ["git", "-C", working, "rev-parse", "HEAD"], text=True,
        ).strip()
        subprocess.run(["git", "init", "--bare", "-q", remote], check=True)
        subprocess.run(
            ["git", "-C", remote, "config", "uploadpack.allowFilter", "true"],
            check=True,
        )
        subprocess.run(["git", "-C", working, "remote", "add", "origin", remote], check=True)
        subprocess.run(
            ["git", "-C", working, "push", "-q", "origin", "28.x:refs/heads/28.x"],
            check=True,
        )
        return working, remote, pinned, descendant

    def test_mixed_version_untagged_branch_accepts_only_reachable_descendant_head(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _working, remote, pinned, descendant = self.make_mixed_version_remote(root)
            source = {
                "version": "v28.4.0",
                "repository": str(remote),
                "source_ref": "refs/heads/28.x",
                "ref_object": pinned,
                "commit": pinned,
                "tag_kind": "untagged-release-branch",
            }
            with mock.patch("builtins.print") as reported:
                self.assertEqual(builder.remote_objects(source), descendant)
            self.assertTrue(any(
                descendant in " ".join(str(argument) for argument in call.args)
                for call in reported.call_args_list
            ))

    def test_mixed_version_untagged_branch_rejects_ls_remote_fetch_race(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _working, remote, pinned, _descendant = self.make_mixed_version_remote(root)
            source = {
                "version": "v28.4.0",
                "repository": str(remote),
                "source_ref": "refs/heads/28.x",
                "ref_object": pinned,
                "commit": pinned,
                "tag_kind": "untagged-release-branch",
            }
            original_run = builder.run

            def raced_run(command, **kwargs):
                if command[:2] == ["git", "ls-remote"]:
                    return f"{pinned}\trefs/heads/28.x\n"
                return original_run(command, **kwargs)

            with mock.patch.object(builder, "run", side_effect=raced_run):
                with self.assertRaisesRegex(RuntimeError, "moved during provenance"):
                    builder.remote_objects(source)

    def test_mixed_version_untagged_branch_rejects_missing_ref_and_pin(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _working, remote, _pinned, _descendant = self.make_mixed_version_remote(root)
            source = {
                "version": "v28.4.0",
                "repository": str(remote),
                "source_ref": "refs/heads/missing",
                "ref_object": "0" * 40,
                "commit": "0" * 40,
                "tag_kind": "untagged-release-branch",
            }
            with self.assertRaisesRegex(RuntimeError, "is missing"):
                builder.remote_objects(source)

            source["source_ref"] = "refs/heads/28.x"
            with self.assertRaisesRegex(RuntimeError, "not an ancestor"):
                builder.remote_objects(source)

    def test_mixed_version_untagged_branch_rejects_rewrite_or_unreachable_pin(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            working, remote, pinned, _descendant = self.make_mixed_version_remote(root)
            subprocess.run(
                ["git", "-C", working, "checkout", "-q", "--orphan", "rewritten"],
                check=True,
            )
            (working / "tracked.txt").write_text("rewritten\n", encoding="utf-8")
            subprocess.run(["git", "-C", working, "add", "tracked.txt"], check=True)
            subprocess.run(
                ["git", "-C", working, "commit", "-q", "-m", "rewritten"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", working, "push", "-q", "--force", "origin", "HEAD:refs/heads/28.x"],
                check=True,
            )
            source = {
                "version": "v28.4.0",
                "repository": str(remote),
                "source_ref": "refs/heads/28.x",
                "ref_object": pinned,
                "commit": pinned,
                "tag_kind": "untagged-release-branch",
            }
            with self.assertRaisesRegex(RuntimeError, "not an ancestor"):
                builder.remote_objects(source)

    def test_mixed_version_tags_remain_exact_when_remote_tag_moves(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            working, remote, pinned, descendant = self.make_mixed_version_remote(root)
            subprocess.run(["git", "-C", working, "tag", "v28.4.0", pinned], check=True)
            subprocess.run(
                ["git", "-C", working, "push", "-q", "origin", "refs/tags/v28.4.0"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", working, "tag", "-f", "v28.4.0", descendant],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            subprocess.run(
                ["git", "-C", working, "push", "-q", "--force", "origin", "refs/tags/v28.4.0"],
                check=True,
            )
            source = {
                "version": "v28.4.0",
                "repository": str(remote),
                "source_ref": "refs/tags/v28.4.0",
                "ref_object": pinned,
                "commit": pinned,
                "tag_kind": "lightweight",
            }
            with self.assertRaisesRegex(RuntimeError, "provenance changed"):
                builder.remote_objects(source)

    def test_mixed_version_check_isolates_datadir_and_home(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy_home = root / "legacy-home"
            legacy_home.mkdir()
            (legacy_home / ".blackmore").mkdir()
            binary = root / "blackcoind"
            binary.write_text(
                "#!/usr/bin/env python3\n"
                "import os\n"
                "from pathlib import Path\n"
                "import sys\n"
                "datadirs = [a.split('=', 1)[1] for a in sys.argv "
                "if a.startswith('-datadir=')]\n"
                "isolated = (len(datadirs) == 1 "
                "and Path(datadirs[0]).is_dir() "
                "and not (Path(os.environ['HOME']) / '.blackmore').exists())\n"
                "print('Blackcoin version v30.1.0' if isolated "
                "else 'Blackcoin first-run migration: 0%')\n",
                encoding="utf8",
            )
            binary.chmod(0o755)
            with mock.patch.dict(os.environ, {"HOME": str(legacy_home)}):
                self.assertEqual(
                    builder.verified_reported_version(
                        binary,
                        "v30.1.0",
                        expected_product="Blackcoin",
                        scratch_root=root,
                    ),
                    "Blackcoin version v30.1.0",
                )

    def test_mixed_version_check_accepts_historical_product_roles(self):
        builder = load_mixed_version_module("build_previous_releases")
        cases = (
            ("blackcoind", "Blackcoin More version v26.2.0"),
            ("blackcoin-cli", "Blackcoin More RPC client version v26.2.0"),
        )
        for role, banner in cases:
            with self.subTest(role=role):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    binary = root / role
                    binary.write_text(
                        f"#!/bin/sh\nprintf '%s\\n' '{banner}'\n",
                        encoding="utf8",
                    )
                    binary.chmod(0o755)
                    self.assertEqual(
                        builder.verified_reported_version(
                            binary,
                            "v26.2.0",
                            expected_product="Blackcoin More",
                            scratch_root=root,
                        ),
                        banner,
                    )

    def test_mixed_version_check_rejects_wrong_version(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "blackcoind"
            binary.write_text(
                "#!/bin/sh\nprintf '%s\\n' 'Blackcoin version v29.0.0'\n",
                encoding="utf8",
            )
            binary.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "unexpected version"):
                builder.verified_reported_version(
                    binary,
                    "v30.1.0",
                    expected_product="Blackcoin",
                    scratch_root=root,
                )

    def test_mixed_version_check_rejects_substring_collision(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "blackcoind"
            binary.write_text(
                "#!/bin/sh\nprintf '%s\\n' 'Blackcoin version v130.1.0'\n",
                encoding="utf8",
            )
            binary.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "unexpected version"):
                builder.verified_reported_version(
                    binary,
                    "v30.1.0",
                    expected_product="Blackcoin",
                    scratch_root=root,
                )

    def test_mixed_version_check_rejects_executable_role_mismatch(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "blackcoin-cli"
            binary.write_text(
                "#!/bin/sh\nprintf '%s\\n' 'Blackcoin version v30.1.0'\n",
                encoding="utf8",
            )
            binary.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "unexpected version"):
                builder.verified_reported_version(
                    binary,
                    "v30.1.0",
                    expected_product="Blackcoin",
                    scratch_root=root,
                )

    def test_mixed_version_check_rejects_untrusted_or_leading_banner(self):
        builder = load_mixed_version_module("build_previous_releases")
        banners = (
            "Othercoin version v30.1.0",
            "Blackcoin first-run migration: 0%\\nBlackcoin version v30.1.0",
        )
        for banner in banners:
            with self.subTest(banner=banner):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    binary = root / "blackcoind"
                    binary.write_text(
                        "#!/bin/sh\nprintf '%b\\n' " + repr(banner) + "\n",
                        encoding="utf8",
                    )
                    binary.chmod(0o755)
                    with self.assertRaisesRegex(RuntimeError, "unexpected version"):
                        builder.verified_reported_version(
                            binary,
                            "v30.1.0",
                            expected_product="Blackcoin",
                            scratch_root=root,
                        )

    def test_mixed_version_check_rejects_cross_product_banner(self):
        builder = load_mixed_version_module("build_previous_releases")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "blackcoind"
            binary.write_text(
                "#!/bin/sh\nprintf '%s\\n' 'Blackcoin More version v30.1.0'\n",
                encoding="utf8",
            )
            binary.chmod(0o755)
            with self.assertRaisesRegex(RuntimeError, "unexpected version"):
                builder.verified_reported_version(
                    binary,
                    "v30.1.0",
                    expected_product="Blackcoin",
                    scratch_root=root,
                )

    def test_unsigned_canary_manifest_is_bound_to_label_and_exact_source(self):
        generator = load_module("generate_canary_manifest")
        package_label = "30.1.1-alpha1"
        prefix = f"Blackcoin-{package_label}-{SOURCE_SHA}-"
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            (artifacts / f"{prefix}Linux-x86_64.tar.gz").write_bytes(b"canary")
            (artifacts / f"{prefix}linux-64-bit-SOURCE_COMMIT.txt").write_text(
                SOURCE_SHA + "\n", encoding="utf-8"
            )
            (artifacts / f"{prefix}REPRODUCIBILITY.txt").write_text(
                reproducibility_report(package_label, "alpha", "30.1.1rc1", artifacts),
                encoding="utf-8",
            )
            (artifacts / f"{prefix}UNSIGNED-CANARY.txt").write_text(
                "UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE\n"
                f"package_label={package_label}\n"
                "prerelease_channel=alpha\n"
                "configured_version=30.1.1rc1\n"
                f"source_commit={SOURCE_SHA}\n"
                "workflow_run_id=12345\n"
                "signed=false\n"
                "developer_id_signed=false\n"
                "macos_adhoc_signed=false\n"
                "notarized=false\npublished=false\n",
                encoding="utf-8",
            )
            output = artifacts / f"{prefix}MANIFEST-UNSIGNED.json"

            manifest = generator.generate_manifest(
                artifacts=artifacts,
                package_label=package_label,
                source_version="30.1.1",
                configured_version="30.1.1rc1",
                source_sha=SOURCE_SHA,
                release_candidate="1",
                workflow_run_id="12345",
                output=output,
            )

            self.assertEqual(manifest["classification"], "UNSIGNED_CANARY_NOT_FOR_PRODUCTION")
            self.assertEqual(manifest["package_label"], package_label)
            self.assertEqual(manifest["prerelease_channel"], "alpha")
            self.assertEqual(manifest["source"]["commit"], SOURCE_SHA)
            self.assertFalse(manifest["release"]["signed"])
            self.assertFalse(manifest["release"]["developer_id_signed"])
            self.assertFalse(manifest["release"]["macos_adhoc_signed"])
            self.assertFalse(manifest["release"]["published"])
            self.assertTrue(output.is_file())
            self.assertTrue(
                all(package_label in subject["name"] and SOURCE_SHA in subject["name"]
                    for subject in manifest["artifacts"])
            )

    def test_unsigned_canary_manifest_rejects_unbound_artifact_names(self):
        generator = load_module("generate_canary_manifest")
        package_label = "30.1.1-alpha1"
        prefix = f"Blackcoin-{package_label}-{SOURCE_SHA}-"
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            (artifacts / "Blackcoin-30.1.1-Linux-x86_64.tar.gz").write_bytes(b"ambiguous")
            (artifacts / f"{prefix}REPRODUCIBILITY.txt").write_text(
                f"package_label={package_label}\n"
                "prerelease_channel=alpha\n"
                "configured_version=30.1.1rc1\n"
                f"source_commit={SOURCE_SHA}\n",
                encoding="utf-8",
            )
            (artifacts / f"{prefix}UNSIGNED-CANARY.txt").write_text(
                "UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE\n"
                f"package_label={package_label}\n"
                "prerelease_channel=alpha\n"
                "configured_version=30.1.1rc1\n"
                f"source_commit={SOURCE_SHA}\n"
                "workflow_run_id=12345\n"
                "signed=false\n"
                "developer_id_signed=false\n"
                "macos_adhoc_signed=false\n"
                "notarized=false\npublished=false\n",
                encoding="utf-8",
            )
            output = artifacts / f"{prefix}MANIFEST-UNSIGNED.json"
            with self.assertRaisesRegex(RuntimeError, "package label and exact source SHA"):
                generator.generate_manifest(
                    artifacts=artifacts,
                    package_label=package_label,
                    source_version="30.1.1",
                    configured_version="30.1.1rc1",
                    source_sha=SOURCE_SHA,
                    release_candidate="1",
                    workflow_run_id="12345",
                    output=output,
                )

    def test_unsigned_beta_manifest_is_bound_to_channel_and_exact_source(self):
        generator = load_module("generate_canary_manifest")
        package_label = "30.1.1-beta1"
        prefix = f"Blackcoin-{package_label}-{SOURCE_SHA}-"
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            (artifacts / f"{prefix}Linux-x86_64.tar.gz").write_bytes(b"beta")
            (artifacts / f"{prefix}linux-64-bit-SOURCE_COMMIT.txt").write_text(
                SOURCE_SHA + "\n", encoding="utf-8"
            )
            (artifacts / f"{prefix}REPRODUCIBILITY.txt").write_text(
                reproducibility_report(package_label, "beta", "30.1.1rc1", artifacts),
                encoding="utf-8",
            )
            (artifacts / f"{prefix}UNSIGNED-CANARY.txt").write_text(
                "UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE\n"
                f"package_label={package_label}\n"
                "prerelease_channel=beta\n"
                "configured_version=30.1.1rc1\n"
                f"source_commit={SOURCE_SHA}\n"
                "workflow_run_id=12345\n"
                "signed=false\n"
                "developer_id_signed=false\n"
                "macos_adhoc_signed=true\n"
                "notarized=false\npublished=false\n",
                encoding="utf-8",
            )
            output = artifacts / f"{prefix}MANIFEST-UNSIGNED.json"

            manifest = generator.generate_manifest(
                artifacts=artifacts,
                package_label=package_label,
                source_version="30.1.1",
                configured_version="30.1.1rc1",
                source_sha=SOURCE_SHA,
                release_candidate="1",
                workflow_run_id="12345",
                output=output,
                macos_adhoc_signed=True,
            )

            self.assertEqual(manifest["package_label"], package_label)
            self.assertEqual(manifest["prerelease_channel"], "beta")
            self.assertEqual(manifest["source"]["commit"], SOURCE_SHA)
            self.assertFalse(manifest["release"]["developer_id_signed"])
            self.assertTrue(manifest["release"]["macos_adhoc_signed"])
            self.assertFalse(manifest["release"]["published"])

    def _canary_fixture(self, artifacts, package_label="30.1.1-alpha1"):
        prefix = f"Blackcoin-{package_label}-{SOURCE_SHA}-"
        (artifacts / f"{prefix}Linux-x86_64.tar.gz").write_bytes(b"canary")
        (artifacts / f"{prefix}Windows-x86_64.zip").write_bytes(b"windows")
        (artifacts / f"{prefix}linux-64-bit-SOURCE_COMMIT.txt").write_text(
            SOURCE_SHA + "\n", encoding="utf-8"
        )
        report = reproducibility_report(package_label, "alpha", "30.1.1rc1", artifacts)
        (artifacts / f"{prefix}UNSIGNED-CANARY.txt").write_text(
            "UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE\n"
            f"package_label={package_label}\n"
            "prerelease_channel=alpha\n"
            "configured_version=30.1.1rc1\n"
            f"source_commit={SOURCE_SHA}\n"
            "workflow_run_id=12345\n"
            "signed=false\n"
            "developer_id_signed=false\n"
            "macos_adhoc_signed=false\n"
            "notarized=false\npublished=false\n",
            encoding="utf-8",
        )
        return prefix, report

    def _generate_canary(self, generator, artifacts, prefix, report_text):
        (artifacts / f"{prefix}REPRODUCIBILITY.txt").write_text(report_text, encoding="utf-8")
        return generator.generate_manifest(
            artifacts=artifacts,
            package_label="30.1.1-alpha1",
            source_version="30.1.1",
            configured_version="30.1.1rc1",
            source_sha=SOURCE_SHA,
            release_candidate="1",
            workflow_run_id="12345",
            output=artifacts / f"{prefix}MANIFEST-UNSIGNED.json",
        )

    def test_canary_manifest_requires_a_valid_digest_for_every_artifact(self):
        generator = load_module("generate_canary_manifest")
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            prefix, report = self._canary_fixture(artifacts)
            self._generate_canary(generator, artifacts, prefix, report)

        lines = report.splitlines()
        windows_entry = next(line for line in lines if line.endswith("Windows-x86_64.zip"))
        bad_reports = {
            "digest entry missing": [line for line in lines if line != windows_entry],
            "appears under more than one target": lines[:-1] + [
                "target=windows-64-bit",
                windows_entry.replace("linux-64-bit/", "windows-64-bit/"),
                lines[-1],
            ],
            "duplicate digest entry": lines[:-1] + [windows_entry, lines[-1]],
            "malformed report line": lines[:-1] + [windows_entry.upper(), lines[-1]],
            "does not match the file": [
                ("0" * 64 + windows_entry[64:]) if line == windows_entry else line
                for line in lines
            ],
            "no digest entry": [line for line in lines if "/" not in line]
            [:4] + [lines[-1]],
        }
        for message, bad in bad_reports.items():
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                artifacts = Path(temporary)
                prefix, _ = self._canary_fixture(artifacts)
                with self.assertRaisesRegex(RuntimeError, message):
                    self._generate_canary(
                        generator, artifacts, prefix, "\n".join(bad) + "\n"
                    )

    def test_reproducibility_report_validator_checks_every_compared_artifact(self):
        validator = load_module("validate_reproducibility_report")
        package_label = "30.1.7-alpha1"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = root / "artifacts"
            for target in ("linux-64-bit", "windows-64-bit"):
                primary = artifacts / f"release-{package_label}-{target}-primary-{SOURCE_SHA}"
                (primary / "sub").mkdir(parents=True)
                (primary / f"{target}.tar.gz").write_bytes(target.encode())
                (primary / "sub" / "nested.txt").write_bytes(b"nested " + target.encode())
            expected = validator.collect_primaries(artifacts, package_label, SOURCE_SHA)
            good = [
                f"package_label={package_label}",
                "prerelease_channel=alpha",
                "configured_version=30.1.7rc1",
            ]
            for target, files in sorted(expected.items()):
                good.append(f"target={target}")
                good += [f"{digest}  {target}/{path}" for path, digest in sorted(files.items())]
            good.append(f"source_commit={SOURCE_SHA}")

            def run(lines):
                report = root / "REPRODUCIBILITY.txt"
                report.write_text("\n".join(lines) + "\n", encoding="utf-8")
                return validator.validate(
                    report, artifacts,
                    package_label=package_label,
                    prerelease_channel="alpha",
                    configured_version="30.1.7rc1",
                    source_sha=SOURCE_SHA,
                )

            self.assertEqual(run(good), 4)
            nested = next(line for line in good if line.endswith("windows-64-bit/sub/nested.txt"))
            cases = {
                "digest entry missing": [line for line in good if line != nested],
                "duplicate digest entry": good[:-1] + [nested, good[-1]],
                "malformed report line": [
                    line.replace("  ", " ") if line == nested else line for line in good
                ],
                "does not match the file": [
                    ("f" * 64 + nested[64:]) if line == nested else line for line in good
                ],
                "not compared": good[:-1]
                + [f"{'a' * 64}  windows-64-bit/extra.bin", good[-1]],
                "unsafe artifact path": good[:-1]
                + [f"{'a' * 64}  windows-64-bit/../x", good[-1]],
                "no source_commit": good[:-1],
                "targets differ": [line for line in good if "linux-64-bit" not in line],
                "does not match the exact source": good[:-1] + ["source_commit=" + "1" * 40],
            }
            for message, lines in cases.items():
                with self.subTest(message=message):
                    with self.assertRaisesRegex(RuntimeError, message):
                        run(lines)

    def test_unsigned_beta2_manifest_is_bound_to_rc2_and_exact_source(self):
        generator = load_module("generate_canary_manifest")
        package_label = "30.1.1-beta2"
        prefix = f"Blackcoin-{package_label}-{SOURCE_SHA}-"
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            (artifacts / f"{prefix}Linux-x86_64.tar.gz").write_bytes(b"beta2")
            (artifacts / f"{prefix}linux-64-bit-SOURCE_COMMIT.txt").write_text(
                SOURCE_SHA + "\n", encoding="utf-8"
            )
            (artifacts / f"{prefix}REPRODUCIBILITY.txt").write_text(
                reproducibility_report(package_label, "beta", "30.1.1rc2", artifacts),
                encoding="utf-8",
            )
            (artifacts / f"{prefix}UNSIGNED-CANARY.txt").write_text(
                "UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE\n"
                f"package_label={package_label}\n"
                "prerelease_channel=beta\n"
                "configured_version=30.1.1rc2\n"
                f"source_commit={SOURCE_SHA}\n"
                "workflow_run_id=12345\n"
                "signed=false\n"
                "developer_id_signed=false\n"
                "macos_adhoc_signed=true\n"
                "notarized=false\npublished=false\n",
                encoding="utf-8",
            )
            output = artifacts / f"{prefix}MANIFEST-UNSIGNED.json"

            manifest = generator.generate_manifest(
                artifacts=artifacts,
                package_label=package_label,
                source_version="30.1.1",
                configured_version="30.1.1rc2",
                source_sha=SOURCE_SHA,
                release_candidate="2",
                workflow_run_id="12345",
                output=output,
                macos_adhoc_signed=True,
            )

            self.assertEqual(manifest["package_label"], package_label)
            self.assertEqual(manifest["configured_version"], "30.1.1rc2")
            self.assertEqual(manifest["release_candidate"], 2)
            self.assertEqual(manifest["prerelease_channel"], "beta")
            self.assertEqual(manifest["source"]["commit"], SOURCE_SHA)

    def test_documentation_lint_preserves_historical_candidate_and_final_identity_modes(self):
        lint = load_path(
            "lint_quantum_doc_invariants",
            TOOLS.parent.parent / "test" / "lint" / "lint-quantum-doc-invariants.py",
        )
        final_configure = (
            "define(_CLIENT_VERSION_MAJOR, 30)\n"
            "define(_CLIENT_VERSION_MINOR, 1)\n"
            "define(_CLIENT_VERSION_BUILD, 5)\n"
            "define(_CLIENT_VERSION_REVISION, 1)\n"
            "define(_CLIENT_VERSION_RC, 0)\n"
            "define(_CLIENT_VERSION_IS_RELEASE, true)\n"
        )
        candidate_configure = (
            "define(_CLIENT_VERSION_MAJOR, 30)\n"
            "define(_CLIENT_VERSION_MINOR, 1)\n"
            "define(_CLIENT_VERSION_BUILD, 5)\n"
            "define(_CLIENT_VERSION_REVISION, 2)\n"
            "define(_CLIENT_VERSION_RC, 1)\n"
            "define(_CLIENT_VERSION_IS_RELEASE, false)\n"
        )
        current_final_configure = (
            "define(_CLIENT_VERSION_MAJOR, 30)\n"
            "define(_CLIENT_VERSION_MINOR, 1)\n"
            "define(_CLIENT_VERSION_BUILD, 5)\n"
            "define(_CLIENT_VERSION_REVISION, 2)\n"
            "define(_CLIENT_VERSION_RC, 0)\n"
            "define(_CLIENT_VERSION_IS_RELEASE, true)\n"
        )
        development_configure = candidate_configure.replace("BUILD, 5", "BUILD, 7").replace("REVISION, 2", "REVISION, 0")
        release_3016_configure = current_final_configure.replace("BUILD, 5", "BUILD, 6").replace("REVISION, 2", "REVISION, 0")
        release_3017_configure = current_final_configure.replace("BUILD, 5", "BUILD, 7").replace("REVISION, 2", "REVISION, 0")
        beta2_configure = (
            "define(_CLIENT_VERSION_MAJOR, 30)\n"
            "define(_CLIENT_VERSION_MINOR, 1)\n"
            "define(_CLIENT_VERSION_BUILD, 1)\n"
            "define(_CLIENT_VERSION_RC, 2)\n"
            "define(_CLIENT_VERSION_IS_RELEASE, false)\n"
        )
        self.assertEqual(
            lint.configured_release_identity(final_configure),
            lint.FINAL_RELEASE_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(candidate_configure),
            lint.CANDIDATE_RELEASE_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(current_final_configure),
            lint.CURRENT_FINAL_RELEASE_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(beta2_configure),
            lint.BETA2_RELEASE_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(release_3016_configure),
            lint.RELEASE_3016_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(release_3017_configure),
            lint.RELEASE_3017_IDENTITY,
        )
        self.assertEqual(
            lint.configured_release_identity(
                (TOOLS.parent.parent / "configure.ac").read_text(encoding="utf-8")),
            lint.RELEASE_3017_IDENTITY,
        )

        for configure, expected in (
            (final_configure, "final"),
            (candidate_configure, "candidate"),
            (current_final_configure, "current_final"),
            (beta2_configure, "beta2"),
            (development_configure, "development"),
            (release_3016_configure, "release_3016"),
            (release_3017_configure, "release_3017"),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "configure.ac").write_text(configure, encoding="utf-8")
                failures = []
                with mock.patch.object(lint, "check_final_release_identity") as final_check, \
                     mock.patch.object(lint, "check_candidate_release_identity") as candidate_check, \
                     mock.patch.object(lint, "check_current_final_release_identity") as current_final_check, \
                     mock.patch.object(lint, "check_beta2_release_identity") as beta2_check, \
                     mock.patch.object(lint, "check_development_release_identity") as development_check, \
                     mock.patch.object(lint, "check_3016_final_release_identity") as release_3016_check, \
                     mock.patch.object(lint, "check_3017_final_release_identity") as release_3017_check:
                    lint.check_release_identity(root, failures)
                self.assertEqual(failures, [])
                self.assertEqual(final_check.call_count, expected == "final")
                self.assertEqual(candidate_check.call_count, expected == "candidate")
                self.assertEqual(current_final_check.call_count, expected == "current_final")
                self.assertEqual(beta2_check.call_count, expected == "beta2")
                self.assertEqual(development_check.call_count, expected == "development")
                self.assertEqual(release_3016_check.call_count, expected == "release_3016")
                self.assertEqual(release_3017_check.call_count, expected == "release_3017")

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "configure.ac").write_text(
                "define(_CLIENT_VERSION_MAJOR, 30)\n"
                "define(_CLIENT_VERSION_MINOR, 1)\n"
                "define(_CLIENT_VERSION_BUILD, 5)\n"
                "define(_CLIENT_VERSION_RC, 0)\n"
                "define(_CLIENT_VERSION_IS_RELEASE, false)\n",
                encoding="utf-8",
            )
            failures = []
            lint.check_release_identity(root, failures)
            self.assertEqual(len(failures), 1)
            self.assertIn(
                "historical final 30.1.5.1 RC0/true, candidate 30.1.5.2 RC1/false, final 30.1.5.2 RC0/true, development 30.1.7 positive RC/false, final 30.1.6 RC0/true, final 30.1.7 RC0/true, or replacement Beta 2 30.1.1 RC2/false",
                failures[0],
            )

    def test_unsigned_final_metadata_is_explicit_and_source_bound(self):
        generator = load_module("generate_unsigned_release_metadata")
        version = generator.EXPECTED_VERSION
        self.assertEqual(version, "30.1.7")
        self.assertEqual(generator.EXPECTED_ACKNOWLEDGEMENT, "V30.1.7")
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            required = (
                f"Blackcoin-{version}-Linux-x86_64.tar.gz",
                f"Blackcoin-{version}-Linux-ARM64.tar.gz",
                f"Blackcoin-{version}-Windows-x86_64-Portable.zip",
                f"Blackcoin-{version}-Windows-x86_64-Installer.exe",
                f"Blackcoin-{version}-macOS-Intel-x86_64-Qt-app.tar.gz",
                f"Blackcoin-{version}-macOS-Intel-x86_64-Qt-app.zip",
                f"Blackcoin-{version}-macOS-Apple-Silicon-ARM64-Qt-app.tar.gz",
                f"Blackcoin-{version}-macOS-Apple-Silicon-ARM64-Qt-app.zip",
                f"Blackcoin-{version}-SBOM.spdx.json",
                f"Blackcoin-{version}-provenance.intoto.json",
                f"Blackcoin-{version}-REPRODUCIBILITY.txt",
            )
            for name in required:
                (artifacts / name).write_bytes(name.encode("ascii"))
            (artifacts / "SOURCE_COMMIT.txt").write_text(
                SOURCE_SHA + "\n", encoding="utf-8"
            )
            notice = artifacts / f"Blackcoin-{version}-UNSIGNED-PRODUCTION.txt"
            manifest = artifacts / f"Blackcoin-{version}-UNSIGNED-PRODUCTION.json"
            document = generator.generate_metadata(
                artifacts=artifacts,
                version=version,
                source_sha=SOURCE_SHA,
                tag=f"v{version}",
                workflow_run_id="12345",
                acknowledgement=generator.EXPECTED_ACKNOWLEDGEMENT,
                notice=notice,
                manifest=manifest,
                macos_adhoc_signed=True,
            )

            self.assertEqual(
                document["classification"],
                "SOURCE_SIGNED_PLATFORM_UNSIGNED_PRODUCTION_RELEASE",
            )
            self.assertEqual(document["source"]["commit"], SOURCE_SHA)
            self.assertEqual(document["source"]["tag_type"], "annotated-ssh-signed")
            for signature in ("commit_signature", "tag_signature"):
                with self.subTest(signature=signature):
                    self.assertEqual(document["source"][signature]["format"], "ssh")
                    self.assertEqual(
                        document["source"][signature]["signer"], "Blackcoin-Dev"
                    )
                    self.assertEqual(
                        document["source"][signature]["key_fingerprint"],
                        FINGERPRINT,
                    )
                    self.assertTrue(
                        document["source"][signature]["github_verified"]
                    )
            self.assertTrue(document["authorization"]["acknowledged"])
            self.assertTrue(
                document["authorization"]["protected_environment_gate_required"]
            )
            self.assertFalse(
                document["authorization"]["independent_environment_review_required"]
            )
            for field in (
                "source_commit_openpgp_signed",
                "tag_openpgp_signed",
                "checksums_openpgp_signed",
                "provenance_openpgp_signed",
                "packages_code_signed",
                "authenticode_signed",
                "developer_id_signed",
                "notarized",
            ):
                with self.subTest(field=field):
                    self.assertFalse(document["release"][field])
            for field in (
                "source_commit_signed",
                "source_commit_github_verified",
                "tag_signed",
                "tag_github_verified",
            ):
                with self.subTest(field=field):
                    self.assertTrue(document["release"][field])
            self.assertEqual(document["release"]["source_commit_signature_format"], "ssh")
            self.assertEqual(document["release"]["tag_signature_format"], "ssh")
            self.assertEqual(document["release"]["source_commit_signer"], "Blackcoin-Dev")
            self.assertEqual(document["release"]["tag_signer"], "Blackcoin-Dev")
            self.assertEqual(
                document["release"]["source_commit_signing_key_fingerprint"],
                FINGERPRINT,
            )
            self.assertEqual(
                document["release"]["tag_signing_key_fingerprint"],
                FINGERPRINT,
            )
            self.assertTrue(document["release"]["macos_adhoc_signed"])
            self.assertTrue(
                document["integrity"]["reproducibility"]["current_source_rerun"]
            )
            self.assertEqual(
                document["integrity"]["reproducibility"]["report"],
                f"Blackcoin-{version}-REPRODUCIBILITY.txt",
            )
            self.assertTrue(document["integrity"]["github_build_provenance_attestation"])
            self.assertTrue(document["integrity"]["github_sbom_attestation"])
            notice_text = notice.read_text(encoding="utf-8")
            self.assertIn("SOURCE-SIGNED, PLATFORM-UNSIGNED", notice_text)
            self.assertIn(
                "exact source commit and annotated tag are SSH-signed by Blackcoin-Dev",
                notice_text,
            )
            self.assertIn("and verified by GitHub", notice_text)
            self.assertIn(
                "These Git-object signatures do not code-sign the packages.",
                notice_text,
            )
            self.assertIn(
                "exact-source duplicate-builder reproducibility report",
                notice_text,
            )
            self.assertTrue(notice.name.endswith("-UNSIGNED-PRODUCTION.txt"))
            self.assertTrue(manifest.name.endswith("-UNSIGNED-PRODUCTION.json"))
            self.assertTrue(manifest.is_file())

    def test_unsigned_final_metadata_rejects_missing_ack_or_signature_asset(self):
        generator = load_module("generate_unsigned_release_metadata")
        version = generator.EXPECTED_VERSION
        with tempfile.TemporaryDirectory() as temporary:
            artifacts = Path(temporary)
            for name in (
                f"Blackcoin-{version}-Linux-x86_64.tar.gz",
                f"Blackcoin-{version}-Linux-ARM64.tar.gz",
                f"Blackcoin-{version}-Windows-x86_64-Portable.zip",
                f"Blackcoin-{version}-Windows-x86_64-Installer.exe",
                f"Blackcoin-{version}-macOS-Intel-x86_64-Qt-app.tar.gz",
                f"Blackcoin-{version}-macOS-Intel-x86_64-Qt-app.zip",
                f"Blackcoin-{version}-macOS-Apple-Silicon-ARM64-Qt-app.tar.gz",
                f"Blackcoin-{version}-macOS-Apple-Silicon-ARM64-Qt-app.zip",
                f"Blackcoin-{version}-SBOM.spdx.json",
                f"Blackcoin-{version}-provenance.intoto.json",
                f"Blackcoin-{version}-REPRODUCIBILITY.txt",
            ):
                (artifacts / name).write_bytes(b"artifact")
            (artifacts / "SOURCE_COMMIT.txt").write_text(
                SOURCE_SHA + "\n", encoding="utf-8"
            )
            notice = artifacts / f"Blackcoin-{version}-UNSIGNED-PRODUCTION.txt"
            manifest = artifacts / f"Blackcoin-{version}-UNSIGNED-PRODUCTION.json"
            arguments = dict(
                artifacts=artifacts,
                version=version,
                source_sha=SOURCE_SHA,
                tag=f"v{version}",
                workflow_run_id="12345",
                notice=notice,
                manifest=manifest,
                macos_adhoc_signed=True,
            )
            with self.assertRaisesRegex(RuntimeError, "acknowledgement does not match"):
                generator.generate_metadata(acknowledgement="yes", **arguments)

            wrong_version_arguments = dict(arguments)
            wrong_version_arguments.update({
                "version": "30.1.4",
                "tag": "v30.1.4",
            })
            with self.assertRaisesRegex(
                RuntimeError,
                "version must match the authorized release: 30.1.7",
            ):
                generator.generate_metadata(
                    acknowledgement=generator.EXPECTED_ACKNOWLEDGEMENT,
                    **wrong_version_arguments,
                )

            (artifacts / "SHA256SUMS.txt.asc").write_bytes(b"misleading")
            with self.assertRaisesRegex(RuntimeError, "detached signature is forbidden"):
                generator.generate_metadata(
                    acknowledgement=generator.EXPECTED_ACKNOWLEDGEMENT,
                    **arguments,
                )

    def test_prerelease_workflow_keeps_the_signed_production_gate_separate(self):
        workflow = (TOOLS.parent.parent / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("default: 30.1.7-beta1", workflow)
        self.assertIn("CALLER_WORKFLOW_SHA: ${{ github.workflow_sha }}", workflow)
        self.assertIn('test "$CALLER_WORKFLOW_SHA" = "$TARGET_SHA"', workflow)
        self.assertIn('test "$EVENT_SHA" = "$TARGET_SHA"', workflow)
        self.assertIn("-(alpha|beta)", workflow)
        self.assertIn(
            'test "$REQUESTED_PACKAGE_LABEL" = "$BASE_VERSION-$PRERELEASE_CHANNEL$RC"',
            workflow,
        )
        self.assertIn("prerelease_channel == 'beta'", workflow)
        self.assertIn('test "$IS_RELEASE" = "false"', workflow)
        self.assertIn('test "$RC" = "0"', workflow)
        self.assertIn('test "$IS_RELEASE" = "true"', workflow)
        self.assertIn("- 'v30.1.7'", workflow)
        self.assertNotIn("- 'v30.1.7-alpha", workflow)
        self.assertNotIn("- 'v30.1.7-beta", workflow)
        self.assertNotIn("30.1.4", workflow)
        self.assertIn("UNSIGNED CANARY ARTIFACTS - NOT A PRODUCTION RELEASE", workflow)
        self.assertIn("Verify non-macOS binary identity", workflow)
        self.assertIn("verify_windows_payload.py identity", workflow)
        self.assertIn('--version "$CONFIGURED_VERSION" --source-sha "$TARGET_SHA"', workflow)
        self.assertIn("verify_windows_payload.py unsigned-archive", workflow)
        self.assertIn("verify_windows_payload.py unsigned-file", workflow)
        self.assertNotIn("grep -aFq -- \"$TARGET_SHA\" \"$pe_binary\"", workflow)
        self.assertNotIn('version_output="$expected_line"', workflow)
        self.assertIn("Verify generated source identity and clean checkout", workflow)
        self.assertIn("BUILD_SOURCE_DIRTY 0", workflow)
        self.assertIn(
            "git status --porcelain=v1 --untracked-files=all", workflow
        )
        self.assertIn("raw-release-${{ needs.resolve-target.outputs.package_label }}", workflow)
        self.assertIn("macos-15-intel", workflow)
        self.assertIn("codesign --force --deep --sign - --timestamp=none", workflow)
        self.assertIn("macos_adhoc_signed=$MACOS_SELECTED", workflow)
        self.assertIn('metadata["LSArchitecturePriority"] = [os.environ["EXPECTED_ARCH"]]', workflow)
        self.assertIn('verify_plist_architecture "$verified_plist"', workflow)
        self.assertIn(
            "Require explicit v30.1.7 signed-source publication acknowledgement",
            workflow,
        )
        self.assertIn("--require-signatures", workflow)
        self.assertIn(f"--signing-fingerprint '{FINGERPRINT}'", workflow)
        self.assertNotIn("--require-unsigned-objects", workflow)
        self.assertIn(
            'commit.get("verification", {}).get("verified") is not True', workflow
        )
        self.assertIn(
            'commit.get("verification", {}).get("reason") != "valid"', workflow
        )
        self.assertIn(
            'tag.get("verification", {}).get("verified") is not True', workflow
        )
        self.assertIn(
            'tag.get("verification", {}).get("reason") != "valid"', workflow
        )
        self.assertIn("generate_unsigned_release_metadata.py", workflow)
        self.assertNotIn("Developer-ID sign and notarize macOS artifacts", workflow)
        self.assertNotIn("Authenticode-sign Windows artifacts", workflow)

    def test_beta_and_production_run_the_extended_functional_gate(self):
        workflow = (TOOLS.parent.parent / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )
        expected = (
            "run_extended_functional: "
            "${{ needs.resolve-target.outputs.publish == 'true' || "
            "needs.resolve-target.outputs.prerelease_channel == 'beta' }}"
        )
        self.assertIn(expected, workflow)
        self.assertNotIn(
            "run_extended_functional: "
            "${{ needs.resolve-target.outputs.publish == 'true' }}",
            workflow,
        )

    def test_reproducibility_requires_identical_bytes(self):
        verifier = load_module("verify_reproducible")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            primary = root / "primary"
            rebuilt = root / "rebuilt"
            primary.mkdir()
            rebuilt.mkdir()
            (primary / "artifact.bin").write_bytes(b"identical")
            (rebuilt / "artifact.bin").write_bytes(b"identical")
            self.assertEqual(verifier.inventory(primary), verifier.inventory(rebuilt))
            (rebuilt / "artifact.bin").write_bytes(b"different")
            self.assertNotEqual(verifier.inventory(primary), verifier.inventory(rebuilt))

    def test_signature_verifier_pins_the_blackcoin_dev_ssh_key(self):
        identity = load_module("verify_source_identity")
        self.assertEqual(identity.EXPECTED_SSH_FINGERPRINT, FINGERPRINT)
        self.assertEqual(
            identity.validate_allowed_signers(),
            identity.PINNED_ALLOWED_SIGNERS.resolve(),
        )

        with tempfile.TemporaryDirectory() as temporary:
            wrong_principal = Path(temporary) / "wrong-principal.allowed_signers"
            key_fields = identity.PINNED_ALLOWED_SIGNERS.read_text(
                encoding="utf-8"
            ).split()
            wrong_principal.write_text(
                f"attacker@example.invalid {key_fields[1]} {key_fields[2]}\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeError, "principal is not Blackcoin-Dev"):
                identity.validate_allowed_signers(wrong_principal, FINGERPRINT)

    def test_ssh_signature_verifier_accepts_commit_and_tag_and_rejects_substitution(self):
        identity = load_module("verify_source_identity")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repository = root / "repository"
            repository.mkdir()
            signing_key = root / "signing-key"
            wrong_key = root / "wrong-key"

            for key in (signing_key, wrong_key):
                subprocess.run(
                    ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )

            def public_key_fields(key):
                return key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]

            key_type, encoded_key = public_key_fields(signing_key)
            fingerprint = identity.ssh_public_key_fingerprint(encoded_key)
            allowed_signers = root / "allowed_signers"
            allowed_signers.write_text(
                f"{identity.EXPECTED_EMAIL} {key_type} {encoded_key}\n",
                encoding="utf-8",
            )
            wrong_type, wrong_encoded_key = public_key_fields(wrong_key)
            wrong_fingerprint = identity.ssh_public_key_fingerprint(wrong_encoded_key)
            wrong_allowed_signers = root / "wrong.allowed_signers"
            wrong_allowed_signers.write_text(
                f"{identity.EXPECTED_EMAIL} {wrong_type} {wrong_encoded_key}\n",
                encoding="utf-8",
            )

            def run_git(*arguments):
                return subprocess.run(
                    ["git", *arguments],
                    cwd=repository,
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ).stdout.strip()

            run_git("init", "--quiet")
            run_git("config", "user.name", identity.EXPECTED_NAME)
            run_git("config", "user.email", identity.EXPECTED_EMAIL)
            run_git("config", "gpg.format", "ssh")
            run_git("config", "user.signingkey", str(signing_key))
            run_git("commit", "--allow-empty", "-S", "-m", "signed")
            signed_commit = run_git("rev-parse", "HEAD")
            run_git("tag", "-s", "-m", "signed", "vtest-signed", signed_commit)
            run_git("tag", "-a", "-m", "unsigned", "vtest-unsigned", signed_commit)
            run_git("commit", "--allow-empty", "--no-gpg-sign", "-m", "unsigned")
            unsigned_commit = run_git("rev-parse", "HEAD")

            original_directory = Path.cwd()
            try:
                os.chdir(repository)
                identity.verify_ssh_signature(
                    signed_commit,
                    "commit",
                    fingerprint,
                    allowed_signers,
                )
                identity.verify_ssh_signature(
                    "refs/tags/vtest-signed",
                    "tag",
                    fingerprint,
                    allowed_signers,
                )
                with self.assertRaisesRegex(RuntimeError, "pinned Blackcoin-Dev SSH"):
                    identity.verify_ssh_signature(
                        unsigned_commit,
                        "commit",
                        fingerprint,
                        allowed_signers,
                    )
                with self.assertRaisesRegex(RuntimeError, "pinned Blackcoin-Dev SSH"):
                    identity.verify_ssh_signature(
                        "refs/tags/vtest-unsigned",
                        "tag",
                        fingerprint,
                        allowed_signers,
                    )
                with self.assertRaisesRegex(RuntimeError, "pinned Blackcoin-Dev SSH"):
                    identity.verify_ssh_signature(
                        signed_commit,
                        "commit",
                        wrong_fingerprint,
                        wrong_allowed_signers,
                    )
            finally:
                os.chdir(original_directory)

    def test_unsigned_identity_policy_rejects_embedded_signatures(self):
        identity = load_module("verify_source_identity")
        unsigned_commit = "tree 0123456789abcdef\nauthor Blackcoin-Dev\n\nmessage"
        unsigned_tag = (
            "object 0123456789abcdef\ntype commit\ntag v30.1.1\n"
            "tagger Blackcoin-Dev\n\nrelease"
        )
        with mock.patch.object(identity, "git", return_value=unsigned_commit):
            identity.verify_unsigned_object("HEAD", "commit")
        with mock.patch.object(identity, "git", return_value=unsigned_tag):
            identity.verify_unsigned_object("refs/tags/v30.1.1", "tag")

        signed_commit = (
            "tree 0123456789abcdef\n"
            "gpgsig -----BEGIN PGP SIGNATURE-----\n continuation\n\nmessage"
        )
        with mock.patch.object(identity, "git", return_value=signed_commit):
            with self.assertRaisesRegex(RuntimeError, "embedded commit signature"):
                identity.verify_unsigned_object("HEAD", "commit")
        with mock.patch.object(
            identity,
            "git",
            return_value=unsigned_tag + "\n-----BEGIN PGP SIGNATURE-----\n",
        ):
            with self.assertRaisesRegex(RuntimeError, "embedded tag signature"):
                identity.verify_unsigned_object("refs/tags/v30.1.1", "tag")

    def test_external_authors_need_signed_maintainer_integration(self):
        identity = load_module("verify_source_identity")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            key = root / "test-key"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           check=True)
            key_type, encoded, *_ = key.with_suffix(".pub").read_text(encoding="ascii").split()
            fingerprint = identity.ssh_public_key_fingerprint(encoded)
            signers = root / "signers"
            signers.write_text(f"{identity.EXPECTED_EMAIL} {key_type} {encoded}\n", encoding="ascii")

            def run(*args):
                return subprocess.check_output(["git", "-C", str(repo), *args], encoding="utf-8").strip()

            run("init", "-q", "-b", "main")
            run("config", "user.name", identity.EXPECTED_NAME)
            run("config", "user.email", identity.EXPECTED_EMAIL)
            run("config", "gpg.format", "ssh")
            run("config", "user.signingkey", str(key))
            run("commit", "-q", "--allow-empty", "-S", "-m", "base")
            base = run("rev-parse", "HEAD")
            run("switch", "-qc", "contributor")
            run("-c", "user.name=Outside Author", "-c", "user.email=outside@example.org",
                "commit", "-q", "--no-gpg-sign", "--allow-empty", "-m", "fixture patch")
            patch = run("rev-parse", "HEAD")
            run("switch", "-q", "main")
            run("merge", "--no-ff", "--no-gpg-sign", "-m", "unsigned integration", patch)
            unsigned_merge = run("rev-parse", "HEAD")
            run("switch", "-qc", "signed-integration", base)
            run("merge", "--no-ff", "-S", "-m", "reviewed integration", patch)
            signed_merge = run("rev-parse", "HEAD")
            run("commit", "-q", "--no-gpg-sign", "--allow-empty", "-m", "unsigned team change")
            unsigned_team = run("rev-parse", "HEAD")

            previous = Path.cwd()
            try:
                os.chdir(repo)
                with mock.patch.object(identity, "CONTRIBUTOR_POLICY_BASE", base), \
                        mock.patch.object(identity, "PINNED_ALLOWED_SIGNERS", signers), \
                        mock.patch.object(identity, "EXPECTED_SSH_FINGERPRINT", fingerprint):
                    self.assertEqual(identity.verify_history(base, patch, fork_review=True), 1)
                    with self.assertRaisesRegex(RuntimeError, "author is"):
                        identity.verify_history(base, patch)
                    with self.assertRaisesRegex(RuntimeError, "pinned Blackcoin-Dev SSH"):
                        identity.verify_history(base, unsigned_merge)
                    self.assertEqual(identity.verify_history(base, signed_merge), 2)
                    with self.assertRaisesRegex(RuntimeError, "pinned Blackcoin-Dev SSH"):
                        identity.verify_history(base, unsigned_team, fork_review=True)
            finally:
                os.chdir(previous)

    def test_outside_author_cannot_claim_project_identity_in_fork_review(self):
        identity = load_module("verify_source_identity")
        for name, email in ((identity.EXPECTED_NAME, "outside@example.org"),
                            ("Outside Author", identity.EXPECTED_EMAIL.upper()),
                            ("Outside Author", "Blackcoin-Dev@users.noreply.github.com")):
            metadata = "\0".join((name, email, "Outside Author", "outside@example.org", "patch"))
            with self.subTest(name=name, email=email), \
                    mock.patch.object(identity, "git", return_value=metadata):
                with self.assertRaisesRegex(RuntimeError, "expected the release team identity"):
                    identity.verify_commit("1" * 40, allow_external=True, require_team_signature=True)

    def test_fork_review_cannot_enable_release_operations(self):
        identity = load_module("verify_source_identity")
        argv = ["verify_source_identity.py", "--repository", identity.EXPECTED_REPOSITORY,
                "--head", "HEAD", "--fork-pr-review"]
        for options in (["--require-actor"], ["--actor", identity.EXPECTED_ACTOR],
                        ["--tag", "vtest"], ["--require-signatures"], ["--require-unsigned-objects"],
                        ["--signing-fingerprint", identity.EXPECTED_SSH_FINGERPRINT]):
            with self.subTest(options=options), mock.patch.object(sys, "argv", argv + options):
                with self.assertRaisesRegex(RuntimeError, "cannot be used for a release"):
                    identity.main()

    def test_source_identity_legacy_email_exception_is_sha_pinned(self):
        identity = load_module("verify_source_identity")
        legacy_sha = "4f87d05a741013d1e55fd9caa1c2a1cc4a6e570d"
        legacy_metadata = (
            "Blackcoin-Dev\0Blackcoin-Dev@users.noreply.github.com\0"
            "Blackcoin-Dev\0Blackcoin-Dev@users.noreply.github.com\0"
            "Add project website link"
        )
        with mock.patch.object(identity, "git", return_value=legacy_metadata):
            identity.verify_commit(legacy_sha)
            with self.assertRaisesRegex(RuntimeError, "expected the release team identity"):
                identity.verify_commit("0" * 40)

        mismatched = legacy_metadata.replace(
            "Blackcoin-Dev@users.noreply.github.com\0Add",
            "attacker@example.invalid\0Add",
        )
        with mock.patch.object(identity, "git", return_value=mismatched):
            with self.assertRaisesRegex(RuntimeError, "committer is"):
                identity.verify_commit(legacy_sha)

    def test_source_identity_attribution_exception_is_limited_to_published_history(self):
        identity = load_module("verify_source_identity")
        commit = "0" * 40
        prefix = (
            "Blackcoin-Dev\0"
            "298119138+Blackcoin-Dev@users.noreply.github.com\0"
            "Blackcoin-Dev\0"
            "298119138+Blackcoin-Dev@users.noreply.github.com\0"
        )
        canonical = identity.LEGACY_ATTRIBUTION_TRAILER
        with mock.patch.object(identity, "git", return_value=prefix + "Release fixes\n\n" + canonical), \
                mock.patch.object(identity, "legacy_attribution_commits", return_value=frozenset({commit})):
            identity.verify_commit(commit)
            with self.assertRaisesRegex(RuntimeError, "contributor-attribution trailer"):
                identity.verify_commit("1" * 40)
        with mock.patch.object(identity, "git", return_value=prefix + "Release fixes"), \
                mock.patch.object(identity, "legacy_attribution_commits") as legacy:
            identity.verify_commit("1" * 40)
            legacy.assert_not_called()
        for message in (
            "Release fixes\n\n" + canonical + "\n" + canonical,
            "Release fixes\n\nCo-Authored-By: Other <other@example.invalid>",
            "Release fixes\n\nCo-authored-by: Codex <noreply@openai.com>",
            "Release fixes\n\n" + canonical + " ",
            "Release fixes\n\nCo-Developed-By: Codex <noreply@openai.com>",
            canonical + "\n\nRelease fixes",
        ):
            with self.subTest(message=message), mock.patch.object(identity, "git", return_value=prefix + message), \
                    mock.patch.object(identity, "legacy_attribution_commits", return_value=frozenset({commit})):
                with self.assertRaisesRegex(RuntimeError, "contributor-attribution trailer"):
                    identity.verify_commit(commit)

    def test_source_identity_historical_attribution_uses_immutable_ancestry(self):
        identity = load_module("verify_source_identity")
        with mock.patch.object(identity, "git", return_value="a" * 40 + "\n" + "b" * 40) as command:
            expected = frozenset({"a" * 40, "b" * 40})
            self.assertEqual(identity.legacy_attribution_commits(), expected)
            self.assertEqual(identity.legacy_attribution_commits(), expected)
            command.assert_called_once_with("rev-list", "5fe9a3dfa9749b70d61da66635fcde0fc107fa64", "--")

    def test_source_identity_github_merge_exception_is_sha_pinned(self):
        identity = load_module("verify_source_identity")
        merge_shas = (
            "957b41d22c8d96131a0ec87fff1e2f4c20a5caa2",
            "19baffef25af36e177db2975780e0641b59753aa",
            "e85668ed26ef75d92e234488cbd85e146f6ffd5a",
            "f2c046242c45c6c58ffd5702a3251ca5d5f9f06e",
            "5b06e327997424072d8ed97cf0a2c2ec58dacc72",
            "02672ab80857f063f1bf0dd00f2ceabee73c3f0d",
            "38d57d41cc0c1fbdc623cf29a1d8df4fdc3e8746",
        )
        merge_metadata = (
            "Blackcoin-Dev\0"
            "298119138+Blackcoin-Dev@users.noreply.github.com\0"
            "GitHub\0noreply@github.com\0Merge v30.1.1 final integration"
        )
        with mock.patch.object(identity, "git", return_value=merge_metadata):
            for merge_sha in merge_shas:
                identity.verify_commit(merge_sha)
            with self.assertRaisesRegex(RuntimeError, "committer is"):
                identity.verify_commit("0" * 40)

        untrusted_author = merge_metadata.replace(
            "Blackcoin-Dev\0", "attacker\0", 1,
        )
        with mock.patch.object(identity, "git", return_value=untrusted_author):
            with self.assertRaisesRegex(RuntimeError, "author is"):
                identity.verify_commit(merge_shas[-1])

        untrusted_committer = merge_metadata.replace(
            "GitHub\0noreply@github.com", "GitHub\0attacker@example.invalid",
        )
        with mock.patch.object(identity, "git", return_value=untrusted_committer):
            with self.assertRaisesRegex(RuntimeError, "committer is"):
                identity.verify_commit(merge_shas[-1])

        extra_attribution = merge_metadata + "\nCo-authored-by: Other <other@example.invalid>"
        with mock.patch.object(identity, "git", return_value=extra_attribution):
            with self.assertRaisesRegex(RuntimeError, "contributor-attribution trailer"):
                identity.verify_commit(merge_shas[-1])

    def test_windows_payload_inventory_is_exact_and_excludes_test_binary(self):
        verifier = load_module("verify_windows_payload")
        self.assertIn("blackcoin-util.exe", verifier.EXPECTED_EXECUTABLES)
        self.assertNotIn("test_blackcoin.exe", verifier.EXPECTED_EXECUTABLES)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root / "payload"
            payload.mkdir()
            for name in verifier.EXPECTED_EXECUTABLES:
                (payload / name).write_bytes(name.encode("ascii"))
            self.assertEqual(
                tuple(path.name for path in verifier.verify_directory(payload)),
                verifier.EXPECTED_EXECUTABLES,
            )

            archive = root / "portable.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                for name in verifier.EXPECTED_EXECUTABLES:
                    zipped.write(payload / name, name)
            self.assertEqual(verifier.verify_archive(archive), verifier.EXPECTED_EXECUTABLES)

            unsafe_archive = root / "unsafe-portable.zip"
            with zipfile.ZipFile(unsafe_archive, "w") as zipped:
                for name in verifier.EXPECTED_EXECUTABLES:
                    archived_name = f"../{name}" if name == "blackcoin-cli.exe" else name
                    zipped.write(payload / name, archived_name)
            with self.assertRaisesRegex(RuntimeError, "flat filename"):
                verifier.verify_archive(unsafe_archive)

            (payload / "test_blackcoin.exe").write_bytes(b"forbidden")
            with self.assertRaisesRegex(RuntimeError, "unexpected entries"):
                verifier.verify_directory(payload)

    def test_windows_unsigned_release_verifier_rejects_authenticode(self):
        verifier = load_module("verify_windows_payload")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root / "payload"
            payload.mkdir()
            for name in verifier.EXPECTED_EXECUTABLES:
                self.write_windows_test_pe(payload / name)
            archive = root / "portable.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                for name in verifier.EXPECTED_EXECUTABLES:
                    zipped.write(payload / name, name)

            self.assertEqual(
                verifier.verify_unsigned_archive(archive),
                verifier.EXPECTED_EXECUTABLES,
            )
            installer = root / "installer.exe"
            self.write_windows_test_pe(installer)
            self.assertEqual(verifier.verify_unsigned_file(installer), installer.resolve())

            signed = bytearray((payload / "blackcoin-qt.exe").read_bytes())
            optional_offset = 0x80 + 24
            struct.pack_into(
                "<II", signed, optional_offset + 112 + 4 * 8,
                0x700, 0x80,
            )
            (payload / "blackcoin-qt.exe").write_bytes(signed)
            signed_archive = root / "signed-portable.zip"
            with zipfile.ZipFile(signed_archive, "w") as zipped:
                for name in verifier.EXPECTED_EXECUTABLES:
                    zipped.write(payload / name, name)
            with self.assertRaisesRegex(RuntimeError, "Authenticode certificate table"):
                verifier.verify_unsigned_archive(signed_archive)

            installer.write_bytes(signed)
            with self.assertRaisesRegex(RuntimeError, "Authenticode certificate table"):
                verifier.verify_unsigned_file(installer)

    def test_windows_source_identity_is_bounded_to_clean_x86_64_version_resource(self):
        verifier = load_module("verify_windows_payload")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            valid = root / "blackcoind.exe"
            self.write_windows_identity_pe(valid)
            self.assertEqual(
                verifier.verify_source_identity(valid, "30.1.1rc2", SOURCE_SHA),
                valid.resolve(),
            )

            wrong_commit = root / "wrong-commit.exe"
            self.write_windows_identity_pe(wrong_commit, source_sha="0" * 40)
            with wrong_commit.open("ab") as destination:
                destination.write(SOURCE_SHA.encode("ascii"))
            with self.assertRaisesRegex(RuntimeError, "SourceCommit"):
                verifier.verify_source_identity(wrong_commit, "30.1.1rc2", SOURCE_SHA)

            dirty = root / "dirty.exe"
            self.write_windows_identity_pe(dirty, dirty="1")
            with self.assertRaisesRegex(RuntimeError, "SourceDirty"):
                verifier.verify_source_identity(dirty, "30.1.1rc2", SOURCE_SHA)

            wrong_version = root / "wrong-version.exe"
            self.write_windows_identity_pe(wrong_version, version="30.1.1rc1")
            with self.assertRaisesRegex(RuntimeError, "ConfiguredVersion"):
                verifier.verify_source_identity(wrong_version, "30.1.1rc2", SOURCE_SHA)

            wrong_machine = root / "wrong-machine.exe"
            self.write_windows_identity_pe(wrong_machine, machine=0xAA64)
            with self.assertRaisesRegex(RuntimeError, "x86-64 PE machine"):
                verifier.verify_source_identity(wrong_machine, "30.1.1rc2", SOURCE_SHA)

            pe32 = root / "pe32.exe"
            self.write_windows_identity_pe(pe32, optional_magic=0x010B)
            with self.assertRaisesRegex(RuntimeError, r"expected PE32\+"):
                verifier.verify_source_identity(pe32, "30.1.1rc2", SOURCE_SHA)

            out_of_bounds = bytearray(valid.read_bytes())
            optional_offset = 0x80 + 24
            struct.pack_into(
                "<II", out_of_bounds, optional_offset + 112 + 2 * 8,
                0x1000, 0x900,
            )
            malformed = root / "out-of-bounds.exe"
            malformed.write_bytes(out_of_bounds)
            with self.assertRaisesRegex(RuntimeError, "resource directory"):
                verifier.verify_source_identity(malformed, "30.1.1rc2", SOURCE_SHA)

    def test_windows_daemon_resource_embeds_generated_source_identity(self):
        root = TOOLS.parent.parent
        resource = (root / "src" / "bitcoind-res.rc").read_text(encoding="utf-8")
        makefile = (root / "src" / "Makefile.am").read_text(encoding="utf-8")
        self.assertIn('#include "obj/build.h"', resource)
        self.assertIn('VALUE "ConfiguredVersion",  PACKAGE_VERSION', resource)
        self.assertIn('#define RESOURCE_SOURCE_COMMIT BUILD_SOURCE_COMMIT', resource)
        self.assertIn('#define RESOURCE_SOURCE_COMMIT "unavailable"', resource)
        self.assertIn('#define RESOURCE_SOURCE_DIRTY STRINGIZE(BUILD_SOURCE_DIRTY)', resource)
        self.assertIn('#define RESOURCE_SOURCE_DIRTY "unknown"', resource)
        self.assertIn('VALUE "SourceCommit",       RESOURCE_SOURCE_COMMIT', resource)
        self.assertIn('VALUE "SourceDirty",        RESOURCE_SOURCE_DIRTY', resource)
        self.assertNotIn("#error Exact source identity", resource)
        self.assertIn("bitcoind-res.$(OBJEXT): obj/build.h", makefile)

    def test_macos_app_build_output_is_ignored_with_exact_case(self):
        root = TOOLS.parent.parent
        makefile = (root / "Makefile.am").read_text(encoding="utf-8")
        workflow = (root / ".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertIn(
            "source_status=$(git status --porcelain=v1 --untracked-files=all)",
            workflow,
        )
        self.assertIn("Release source checkout became dirty before compilation", workflow)
        match = re.search(r"^OSX_APP=([^\s]+)$", makefile, re.MULTILINE)
        self.assertIsNotNone(match)
        app = match.group(1)
        self.assertEqual(app, "blackcoin-qt.app")

        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            subprocess.run(["git", "init", "-q", repository], check=True)
            subprocess.run(
                ["git", "-C", repository, "config", "core.ignoreCase", "false"],
                check=True,
            )
            (repository / ".gitignore").write_text(
                (root / ".gitignore").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            exact = f"{app}/Contents/PkgInfo"
            wrong_case = f"{app.upper()}/Contents/PkgInfo"
            subprocess.run(
                ["git", "-C", repository, "check-ignore", "--no-index", "-q", exact],
                check=True,
            )
            subprocess.run(
                [
                    "git", "-C", repository, "check-ignore", "--no-index", "-q",
                    "build-aux/ar-lib",
                ],
                check=True,
            )
            result = subprocess.run(
                ["git", "-C", repository, "check-ignore", "--no-index", "-q", wrong_case],
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)

    def test_windows_installer_must_embed_the_portable_bytes(self):
        verifier = load_module("verify_windows_payload")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload = root / "payload"
            extracted = root / "extracted"
            payload.mkdir()
            extracted.mkdir()
            for name in verifier.EXPECTED_EXECUTABLES:
                content = f"signed:{name}".encode("ascii")
                (payload / name).write_bytes(content)
                destination = extracted / ("root" if name == "blackcoin-qt.exe" else "daemon") / name
                destination.parent.mkdir(exist_ok=True)
                destination.write_bytes(content)

            embedded = verifier.verify_installer_extraction(extracted, payload)
            self.assertEqual(tuple(path.name for path in embedded), verifier.EXPECTED_EXECUTABLES)

            (extracted / "daemon" / "blackcoin-util.exe").write_bytes(b"unsigned-or-different")
            with self.assertRaisesRegex(RuntimeError, "differs from portable"):
                verifier.verify_installer_extraction(extracted, payload)

            (extracted / "daemon" / "blackcoin-util.exe").write_bytes(b"signed:blackcoin-util.exe")
            (extracted / "daemon" / "test_blackcoin.exe").write_bytes(b"forbidden")
            with self.assertRaisesRegex(RuntimeError, "forbidden test executable"):
                verifier.verify_installer_extraction(extracted, payload)

    def test_windows_installer_recipe_uses_production_payload_only(self):
        template = (TOOLS.parent.parent / "share" / "setup.nsi.in").read_text(encoding="utf-8")
        self.assertIn("@BITCOIN_UTIL_NAME@@EXEEXT@", template)
        self.assertNotIn("@BITCOIN_TEST_NAME@@EXEEXT@", template)
        self.assertIn("${BLACKCOIN_PAYLOAD_DIR}", template)
        self.assertIn("${BLACKCOIN_OUTPUT_FILE}", template)

    def test_windows_installer_build_uses_absolute_output_and_sequential_goals(self):
        root = TOOLS.parent.parent
        makefile = (root / "Makefile.am").read_text(encoding="utf-8")
        workflow = (root / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            '-DBLACKCOIN_OUTPUT_FILE="$(abspath $@)"',
            makefile,
        )
        self.assertIn(
            'BITCOIN_WIN_INSTALLER=$PWD/blackcoin-$CONFIGURED_VERSION-win64-setup.exe',
            workflow,
        )
        self.assertIn('for goal in ${{ matrix.goal }}; do', workflow)
        self.assertNotIn('make -j "$MAKEJOBS" ${{ matrix.goal }}', workflow)

    def test_windows_packages_share_one_stripped_payload_and_verify_it_early(self):
        root = TOOLS.parent.parent
        makefile = (root / "Makefile.am").read_text(encoding="utf-8")
        workflow = (root / ".github" / "workflows" / "build.yml").read_text(
            encoding="utf-8"
        )

        self.assertIn("$(RM) -r $(top_builddir)/release", makefile)
        self.assertIn("$(MKDIR_P) $(top_builddir)/release", makefile)
        for binary in (
            "BITCOIND_BIN",
            "BITCOIN_QT_BIN",
            "BITCOIN_CLI_BIN",
            "BITCOIN_TX_BIN",
            "BITCOIN_WALLET_BIN",
            "BITCOIN_UTIL_BIN",
        ):
            self.assertIn(
                f'$(INSTALL_STRIP_PROGRAM) $({binary}) $(top_builddir)/release',
                makefile,
            )

        package_step = re.search(
            r"      - name: Package release assets\n"
            r"(?P<body>.*?)(?=\n      - name: Upload non-macOS release assets)",
            workflow,
            re.DOTALL,
        )
        self.assertIsNotNone(package_step)
        windows_case = re.search(
            r"            windows-64-bit\)\n(?P<body>.*?)\n              ;;",
            package_step.group("body"),
            re.DOTALL,
        )
        self.assertIsNotNone(windows_case)
        windows_body = windows_case.group("body")
        self.assertIn("windows_payload=release", windows_body)
        self.assertIn('normalize_tree "$windows_payload"', windows_body)
        self.assertIn(
            'verify_windows_payload.py directory "$windows_payload"', windows_body
        )
        self.assertIn('"$windows_payload/blackcoind.exe"', windows_body)
        self.assertIn('cd "$windows_payload"', windows_body)
        self.assertNotIn("depends/$HOST/bin", windows_body)
        self.assertIn('7z x -bd -y "-o$installer_verify_dir"', windows_body)
        self.assertIn("verify_windows_payload.py installer", windows_body)
        self.assertIn('--portable-dir "$portable_verify_dir"', windows_body)

    def test_sbom_and_provenance_are_bound_to_artifacts_and_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifacts = root / "artifacts"
            packages = root / "packages"
            artifacts.mkdir()
            packages.mkdir()
            (artifacts / "Blackcoin-30.1.1-test.bin").write_bytes(b"release")
            (packages / "example.mk").write_text(
                "package=example\n"
                "$(package)_version=1.2.3\n"
                "$(package)_sha256_hash=" + "1" * 64 + "\n",
                encoding="utf-8",
            )
            dependency_manifest = root / "dependency-security-manifest.json"
            dependency_manifest.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "dependencies": [
                            {
                                "package": "example",
                                "recipe": "depends/packages/example.mk",
                                "recipe_sha256": hashlib.sha256(
                                    (packages / "example.mk").read_bytes()
                                ).hexdigest(),
                                "version": "1.2.3",
                                "sources": [
                                    {
                                        "url": "https://example.test/example-1.2.3.tar.gz",
                                        "sha256": "1" * 64,
                                    },
                                    {
                                        "url": "https://example.test/example-data-1.2.3.tar.gz",
                                        "sha256": "2" * 64,
                                    },
                                ],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            sbom = artifacts / "Blackcoin-30.1.1-SBOM.spdx.json"
            provenance = artifacts / "Blackcoin-30.1.1-provenance.intoto.json"
            subprocess.run(
                [
                    sys.executable,
                    str(TOOLS / "generate_spdx_sbom.py"),
                    "--artifacts",
                    str(artifacts),
                    "--depends-packages",
                    str(packages),
                    "--dependency-manifest",
                    str(dependency_manifest),
                    "--version",
                    "30.1.1",
                    "--source-sha",
                    SOURCE_SHA,
                    "--source-date-epoch",
                    "1783950000",
                    "--output",
                    str(sbom),
                ],
                check=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(TOOLS / "generate_provenance.py"),
                    "--artifacts",
                    str(artifacts),
                    "--repository",
                    "Blackcoin-Dev/Blackcoin",
                    "--source-sha",
                    SOURCE_SHA,
                    "--version",
                    "30.1.1",
                    "--tag",
                    "v30.1.1",
                    "--workflow-run-id",
                    "12345",
                    "--output",
                    str(provenance),
                ],
                check=True,
            )

            sbom_document = json.loads(sbom.read_text(encoding="utf-8"))
            provenance_document = json.loads(provenance.read_text(encoding="utf-8"))
            self.assertEqual(sbom_document["spdxVersion"], "SPDX-2.3")
            self.assertTrue(
                any(relationship["relationshipType"] == "DEPENDS_ON" for relationship in sbom_document["relationships"])
            )
            dependency_packages = [
                package for package in sbom_document["packages"]
                if package["name"] == "example"
            ]
            self.assertEqual(len(dependency_packages), 1)
            self.assertEqual(
                dependency_packages[0]["downloadLocation"],
                "https://example.test/example-1.2.3.tar.gz",
            )
            self.assertTrue(
                any(
                    package["downloadLocation"] ==
                    "https://example.test/example-data-1.2.3.tar.gz"
                    for package in sbom_document["packages"]
                )
            )
            self.assertEqual(provenance_document["_type"], "https://in-toto.io/Statement/v1")
            self.assertEqual(
                provenance_document["predicate"]["buildDefinition"]["externalParameters"]["source"]["digest"]["gitCommit"],
                SOURCE_SHA,
            )
            subject_names = {subject["name"] for subject in provenance_document["subject"]}
            self.assertIn("Blackcoin-30.1.1-test.bin", subject_names)
            self.assertIn(sbom.name, subject_names)
            self.assertNotIn(provenance.name, subject_names)

    def test_dependency_security_manifest_is_fail_closed(self):
        verifier = load_module("verify_dependency_security")
        repository = TOOLS.parents[1]
        manifest_path = TOOLS / "dependency-security-manifest.json"
        verifier.verify(repository, manifest_path)

        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        document["baselines"]["v30_1_0"] = "0" * 40
        with tempfile.TemporaryDirectory() as temporary:
            mutated = Path(temporary) / "dependency-security-manifest.json"
            mutated.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "immutable review revisions"):
                verifier.verify(repository, mutated)

        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        document["dependencies"][0]["recipe_sha256"] = "0" * 64
        with tempfile.TemporaryDirectory() as temporary:
            mutated = Path(temporary) / "dependency-security-manifest.json"
            mutated.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "recipe changed without a manifest review"):
                verifier.verify(repository, mutated)

        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        document["dependency_delta"].pop()
        with tempfile.TemporaryDirectory() as temporary:
            mutated = Path(temporary) / "dependency-security-manifest.json"
            mutated.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "compare every candidate dependency"):
                verifier.verify(repository, mutated)

        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        document["dependency_update_dispositions"].pop()
        with tempfile.TemporaryDirectory() as temporary:
            mutated = Path(temporary) / "dependency-security-manifest.json"
            mutated.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "lack exact dispositions"):
                verifier.verify(repository, mutated)


class SourceBuildIdentityTests(unittest.TestCase):
    def setUp(self):
        self.root = TOOLS.parents[1]
        self.genbuild = self.root / "share" / "genbuild.sh"

    def make_repository(self, directory):
        repository = directory / "source"
        repository.mkdir()
        subprocess.run(["git", "init", "-q", repository], check=True)
        (repository / "tracked.txt").write_text("identity\n", encoding="utf-8")
        subprocess.run(["git", "-C", repository, "add", "tracked.txt"], check=True)
        subprocess.run([
            "git", "-C", repository,
            "-c", "user.name=Blackcoin-Dev",
            "-c", "user.email=298119138+Blackcoin-Dev@users.noreply.github.com",
            "commit", "-q", "-m", "identity fixture",
        ], check=True)
        source_sha = subprocess.check_output(
            ["git", "-C", repository, "rev-parse", "HEAD"], text=True,
        ).strip()
        return repository, source_sha

    def generate_header(self, repository, directory):
        header = directory / "build.h"
        subprocess.run([self.genbuild, header, repository], check=True)
        return header.read_text(encoding="utf-8")

    def test_untagged_beta_embeds_full_source_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository, source_sha = self.make_repository(directory)
            header = self.generate_header(repository, directory)
            self.assertIn(f'#define BUILD_SOURCE_COMMIT "{source_sha}"', header)
            self.assertIn("#define BUILD_SOURCE_DIRTY 0", header)
            self.assertIn(f'#define BUILD_GIT_COMMIT "{source_sha[:12]}"', header)

    def test_prerelease_and_final_tags_preserve_full_source_identity(self):
        for tag in ("v30.1.1-beta1", "v30.1.1"):
            with self.subTest(tag=tag), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary)
                repository, source_sha = self.make_repository(directory)
                subprocess.run(["git", "-C", repository, "tag", tag], check=True)
                header = self.generate_header(repository, directory)
                self.assertIn(f'#define BUILD_SOURCE_COMMIT "{source_sha}"', header)
                self.assertIn("#define BUILD_SOURCE_DIRTY 0", header)
                self.assertIn(f'#define BUILD_GIT_TAG "{tag}"', header)

    def test_dirty_tree_keeps_commit_but_sets_fail_closed_dirty_bit(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository, source_sha = self.make_repository(directory)
            (repository / "tracked.txt").write_text("changed\n", encoding="utf-8")
            header = self.generate_header(repository, directory)
            self.assertIn(f'#define BUILD_SOURCE_COMMIT "{source_sha}"', header)
            self.assertIn("#define BUILD_SOURCE_DIRTY 1", header)
            self.assertIn(f'#define BUILD_GIT_COMMIT "{source_sha[:12]}-dirty"', header)

    def test_untracked_source_sets_fail_closed_dirty_bit(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository, source_sha = self.make_repository(directory)
            (repository / "untracked-source.cpp").write_text(
                "// could affect a wildcard build\n", encoding="utf-8",
            )
            header = self.generate_header(repository, directory)
            self.assertIn(f'#define BUILD_SOURCE_COMMIT "{source_sha}"', header)
            self.assertIn("#define BUILD_SOURCE_DIRTY 1", header)
            self.assertIn(f'#define BUILD_GIT_COMMIT "{source_sha[:12]}-dirty"', header)

    def test_git_archive_substitutes_full_commit_and_unsubstituted_source_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            repository = directory / "source"
            (repository / "src").mkdir(parents=True)
            (repository / ".gitattributes").write_text(
                "src/clientversion.cpp export-subst\n", encoding="utf-8",
            )
            clientversion = repository / "src" / "clientversion.cpp"
            clientversion.write_text(
                '#define GIT_COMMIT_ID "$Format:%H$"\n', encoding="utf-8",
            )
            subprocess.run(["git", "init", "-q", repository], check=True)
            subprocess.run(["git", "-C", repository, "add", "."], check=True)
            subprocess.run([
                "git", "-C", repository,
                "-c", "user.name=Blackcoin-Dev",
                "-c", "user.email=298119138+Blackcoin-Dev@users.noreply.github.com",
                "commit", "-q", "-m", "archive fixture",
            ], check=True)
            source_sha = subprocess.check_output(
                ["git", "-C", repository, "rev-parse", "HEAD"], text=True,
            ).strip()
            archive = directory / "source.tar"
            subprocess.run([
                "git", "-C", repository, "archive", "--format=tar",
                f"--output={archive}", "HEAD",
            ], check=True)
            with tarfile.open(archive) as source:
                archived = source.extractfile("src/clientversion.cpp").read().decode()
            self.assertIn(f'#define GIT_COMMIT_ID "{source_sha}"', archived)

            no_git = directory / "no-git"
            no_git.mkdir()
            header = directory / "no-git-build.h"
            environment = os.environ.copy()
            environment["BITCOIN_GENBUILD_NO_GIT"] = "1"
            subprocess.run([self.genbuild, header, no_git], check=True, env=environment)
            self.assertNotIn("BUILD_SOURCE_COMMIT", header.read_text(encoding="utf-8"))
            self.assertIn("$Format:%H$", clientversion.read_text(encoding="utf-8"))

    def test_release_verifier_accepts_tagged_display_with_exact_clean_source(self):
        audit = load_path(
            "quantum_witness_inventory_source_identity",
            self.root / "contrib" / "devtools" /
            "quantum_witness_inventory_audit.py",
        )
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / "blackcoind"
            binary.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' 'Blackcoin Core version v30.1.1' "
                f"'Source commit: {SOURCE_SHA}'\n",
                encoding="utf-8",
            )
            binary.chmod(0o755)
            identity = audit.verify_binary(binary, SOURCE_SHA, "blackcoind")
            self.assertEqual(identity["source_commit"], SOURCE_SHA)
            self.assertFalse(identity["source_dirty"])
            self.assertIn("version v30.1.1", identity["version"])

    def test_release_verifier_rejects_dirty_or_unavailable_source_identity(self):
        audit = load_path(
            "quantum_witness_inventory_bad_source_identity",
            self.root / "contrib" / "devtools" /
            "quantum_witness_inventory_audit.py",
        )
        identities = (
            f"Source commit: {SOURCE_SHA} (dirty)",
            "Source commit: unavailable",
        )
        for source_identity in identities:
            with self.subTest(source_identity=source_identity), \
                    tempfile.TemporaryDirectory() as temporary:
                binary = Path(temporary) / "blackcoind"
                binary.write_text(
                    "#!/bin/sh\n"
                    "printf '%s\\n' 'Blackcoin Core version v30.1.1' "
                    f"'{source_identity}'\n",
                    encoding="utf-8",
                )
                binary.chmod(0o755)
                with self.assertRaisesRegex(
                    audit.AuditError, "full immutable source identity is absent or dirty"
                ):
                    audit.verify_binary(binary, SOURCE_SHA, "blackcoind")


class WitnessInventoryAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.audit = load_path(
            "quantum_witness_inventory_audit",
            TOOLS.parents[1] / "contrib" / "devtools" /
            "quantum_witness_inventory_audit.py",
        )
        self.verifier = load_module("verify_quantum_witness_inventory_evidence")
        self.runner = load_module("run_quantum_witness_inventory_gate")
        self.contract_path = TOOLS / "shadow_resource_production_contract.json"
        self.contract = json.loads(self.contract_path.read_text(encoding="utf-8"))
        self.contract_sha = hashlib.sha256(
            self.contract_path.read_bytes()
        ).hexdigest()
        self.bestblock = "a" * 64
        self.muhash = "b" * 64

    def record(self, number, version, handling,
               origin_group="pre_migration_window"):
        version_class = {14: "v14", 15: "v15", 16: "v16"}.get(
            version, "unknown"
        )
        return {
            "txid": f"{number:064x}",
            "vout": number,
            "amount": "1.00000000",
            "scriptPubKey": f"{0x50 + version:02x}20" + "11" * 32,
            "witness_version": version,
            "version_class": version_class,
            "bridge_handling": handling,
            "origin_height": 5_950_100,
            "origin_blockhash": "c" * 64,
            "origin_block_time": 2_000_000_000,
            "coin_time": 2_000_000_000,
            "origin_phase": "gold_rush",
            "origin_group": origin_group,
            "coinbase": False,
            "coinstake": False,
        }

    def binary_identities(self):
        version = (
            "Blackcoin Core version v30.1.1rc1-test\n"
            f"Source commit: {SOURCE_SHA}"
        )
        return {
            "blackcoind": {
                "sha256": "1" * 64,
                "version": version,
                "source_commit": SOURCE_SHA,
                "source_dirty": False,
            },
            "blackcoin_cli": {
                "sha256": "2" * 64,
                "version": version,
                "source_commit": SOURCE_SHA,
                "source_dirty": False,
            },
        }

    def server_identity(self):
        return {
            "launched_by_acceptance_verifier": True,
            "non_daemonized_process": True,
            "pid": 123,
            "executable": "/candidate/blackcoind",
            "executable_sha256": "1" * 64,
            "process_image_binding": {
                "mechanism": "linux_proc_pid_exe",
                "observed_path": "/candidate/blackcoind",
                "sha256": "1" * 64,
            },
            "rpc_endpoint": "127.0.0.1:12345",
            "rpc_authentication": {
                "mechanism": "verifier_owned_cookie",
                "private_directory_mode": "0700",
                "cookie_path": "/private/rpc-auth.cookie",
                "secret_recorded": False,
            },
            "rpc_reported_build": "v30.1.1rc1-test",
            "rpc_reported_source_commit": SOURCE_SHA,
            "rpc_reported_source_dirty": False,
            "wallet_disabled": True,
            "staking_disabled": True,
            "pow_mining_disabled": True,
            "network_frozen_during_snapshot": True,
        }

    def capture_manifest(self, *, captured_at=2_000_000_000):
        return {
            "schema": 2,
            "evidence_kind": "current_live_partial_epoch",
            "contract_sha256": self.contract_sha,
            "target_sha": SOURCE_SHA,
            "network": "main",
            "archive_sha256": "d" * 64,
            "archive_size_bytes": 1,
            "archive_root": "mainnet",
            "captured_at_unix": captured_at,
            "capture_attestation": (
                "protected_operator_confirmed_connected_mainnet_tip"
            ),
            "capture_rpc": {
                "chain": "main",
                "blocks": 5_953_262,
                "headers": 5_953_262,
                "bestblockhash": self.bestblock,
                "initialblockdownload": False,
                "connections": 1,
            },
            "end_height": 5_953_262,
            "end_hash": self.bestblock,
            "pre_gold_rush_hash": "c" * 64,
            "first_gold_rush_hash": "d" * 64,
            "issued_claims": 3,
            "spent_claims": 0,
            "unspent_claims": 3,
        }

    def generate_evidence(self, records, *, dispositions=None,
                          dispositions_sha256=None):
        return self.audit.generate_evidence(
            self.rpc(records),
            source={
                "repository": "https://github.com/Blackcoin-Dev/Blackcoin.git",
                "commit": SOURCE_SHA,
                "clean": True,
            },
            binaries=self.binary_identities(),
            source_sha=SOURCE_SHA,
            server=self.server_identity(),
            dispositions=dispositions,
            dispositions_sha256=dispositions_sha256,
            page_size=1,
        )

    def verify_evidence(self, evidence, manifest, *, now=2_000_000_100,
                        actual_binaries=None):
        manifest_sha = hashlib.sha256(
            json.dumps(manifest, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if actual_binaries is None:
            actual_binaries = evidence["binaries"]
        return self.verifier.verify_evidence_document(
            evidence,
            manifest,
            self.contract,
            target_sha=SOURCE_SHA,
            manifest_sha256=manifest_sha,
            contract_sha256=self.contract_sha,
            actual_binaries=actual_binaries,
            now=now,
        )

    def rehash_evidence(self, evidence):
        evidence.pop("evidence_payload_sha256", None)
        evidence["evidence_payload_sha256"] = hashlib.sha256(
            self.audit.canonical_bytes(evidence)
        ).hexdigest()

    def rpc(self, records, *, moving_page=False, truncate=False):
        def bucket(selected):
            return {
                "count": len(selected),
                "amount": f"{len(selected)}.00000000",
                "amount_atomic": str(len(selected) * 100_000_000),
            }

        def partition(field, cross_field=None):
            keys = {
                f"{record[field]}/{record[cross_field]}" if cross_field else record[field]
                for record in records
            }
            return {
                key: bucket([
                    record for record in records
                    if (f"{record[field]}/{record[cross_field]}" if cross_field
                        else record[field]) == key
                ])
                for key in keys
            }

        def call(method, *params):
            if method == "getblockchaininfo":
                return {
                    "chain": "main",
                    "blocks": 5_953_262,
                    "headers": 5_953_262,
                    "bestblockhash": self.bestblock,
                    "initialblockdownload": False,
                    "pruned": False,
                }
            if method == "getnetworkinfo":
                return {
                    "build": "v30.1.1rc1-test",
                    "source_commit": SOURCE_SHA,
                    "source_dirty": False,
                    "protocolversion": 70016,
                    "subversion": "/Blackcoin:30.1.1/",
                    "networkactive": False,
                }
            if method == "getquantumquasarinfo":
                return {
                    "phase": "gold_rush",
                    "phase_context": "next_block",
                    "active_tip_phase": "gold_rush",
                    "next_block_phase": "gold_rush",
                    "active_tip_height": 5_953_262,
                    "next_block_height": 5_953_263,
                    "lifecycle_schedule_valid": True,
                    "v4_activation_height": 5_950_000,
                    "gold_rush_end_height": 6_192_999,
                    "quantum_migration_end_height": 6_921_999,
                    "shadow_reward_start_height": 5_950_000,
                    "shadow_reward_end_height": 6_192_999,
                    "height_boundaries_authoritative": True,
                    "time_boundaries_are_estimates": True,
                    "shadow_merge_mining_active": True,
                    "shadow_reward_height_active": True,
                    "shadow_reward_next_height": 5_953_263,
                    "quantum_spend_enforcement_active": False,
                    "quantum_migration_outputs_fundable": False,
                    "legacy_addresses_accepted": True,
                    "quantum_address_required": False,
                    "qqp4_activation_disabled": True,
                    "qqp4_activation_height": 0,
                    "qqp4_active_at_tip": False,
                    "qqp4_active_next_block": False,
                    "qqp4_exact_input_required_next_block": False,
                }
            if method == "getblockhash":
                return self.audit.MAINNET_GENESIS_HASH
            if method == "getblockheader":
                return {
                    "hash": self.bestblock,
                    "height": 5_953_262,
                    "time": 2_000_000_000,
                    "confirmations": 1,
                }
            if method == "gettxoutsetinfo":
                return {
                    "height": 5_953_262,
                    "bestblock": self.bestblock,
                    "txouts": 50,
                    "muhash": self.muhash,
                    "total_amount": "100.00000000",
                }
            if method == "getcirculatingsupply":
                return {
                    "schema": "blackcoin.supply.lifecycle.v2",
                    "height": 5_953_262,
                    "evaluation_height": 5_953_263,
                    "bestblock": self.bestblock,
                    "height_boundaries_authoritative": True,
                    "nominal_amount": "100.00000000",
                    "synthetic_non_merkle_nominal_amount": "3.00000000",
                    "goldrush_synthetic_immature_amount": "1.00000000",
                    "goldrush_locked_payout_amount": "2.00000000",
                    "txouts": 50,
                    "goldrush_synthetic_immature_txouts": 1,
                    "goldrush_locked_payout_txouts": 2,
                    "shadow": {
                        "synthetic": True,
                        "merkle_included": False,
                        "issued_count": 3,
                        "issued_nominal_amount": "3.00000000",
                        "spent_count": 0,
                        "spent_nominal_amount": "0.00000000",
                        "unspent_count": 3,
                        "unspent_nominal_amount": "3.00000000",
                        "claimable_next_block": True,
                    },
                }
            if method != "getquantumwitnessinventory":
                raise AssertionError(method)
            _, offset, count, _ = params
            page_records = records[offset:offset + count]
            if truncate and offset:
                page_records = []
            page_end = offset + len(page_records)
            next_offset = page_end if page_end < len(records) else None
            page_bestblock = "e" * 64 if moving_page and offset else self.bestblock
            return {
                "schema": "blackcoin.quantum.witness_inventory.v1",
                "height": 5_953_262,
                "bestblock": page_bestblock,
                "view": "utxos",
                "offset": offset,
                "count": len(page_records),
                "total_records": len(records),
                "next_offset": next_offset,
                "classification": self.audit.INVENTORY_CLASSIFICATION,
                "utxo_snapshot": {
                    "algorithm": "muhash3072",
                    "commitment": self.muhash,
                    "txouts": 50,
                    "excludes_authenticated_zero_value_protocol_markers": True,
                },
                "current_utxos": {
                    "total": {
                        "count": len(records),
                        "amount": f"{len(records)}.00000000",
                        "amount_atomic": str(len(records) * 100_000_000),
                    },
                    "by_version": partition("version_class"),
                    "by_origin_group": partition("origin_group"),
                    "by_origin_phase": partition("origin_phase"),
                    "by_version_and_origin": partition(
                        "version_class", "origin_group",
                    ),
                    "by_bridge_handling": partition("bridge_handling"),
                    "excluded_synthetic_shadow": {
                        "count": 3,
                        "amount": "3.00000000",
                        "amount_atomic": "300000000",
                    },
                },
                "coverage": {
                    "snapshot_current_utxos_exact": True,
                    "snapshot_tip_still_active": True,
                    "snapshot_utxo_commitment_exact": True,
                    "snapshot_includes_mempool": False,
                    "snapshot_includes_synthetic_shadow_outputs": False,
                },
                "records": page_records,
            }
        return call

    def test_zero_result_is_explicit_and_source_bound(self):
        records = []
        server = {
            "launched_by_acceptance_verifier": True,
            "executable_sha256": "1" * 64,
            "process_image_binding": {
                "mechanism": "linux_proc_pid_exe",
                "observed_path": "/candidate/blackcoind",
                "sha256": "1" * 64,
            },
            "rpc_authentication": {
                "mechanism": "verifier_owned_cookie",
                "private_directory_mode": "0700",
                "cookie_path": "/private/rpc-auth.cookie",
                "secret_recorded": False,
            },
            "rpc_reported_build": "v30.1.1rc1-test",
            "rpc_reported_source_commit": SOURCE_SHA,
            "rpc_reported_source_dirty": False,
        }
        evidence = self.audit.generate_evidence(
            self.rpc(records),
            source={"repository": "https://github.com/Blackcoin-Dev/Blackcoin.git",
                    "commit": SOURCE_SHA, "clean": True},
            binaries={"blackcoind": {
                          "sha256": "1" * 64,
                          "version": (
                              "Blackcoin Core version v30.1.1rc1-test\n"
                              f"Source commit: {SOURCE_SHA}"
                          ),
                      },
                      "blackcoin_cli": {"sha256": "2" * 64}},
            source_sha=SOURCE_SHA,
            server=server,
            page_size=1,
        )
        self.assertEqual(evidence["source"]["commit"], SOURCE_SHA)
        self.assertEqual(evidence["snapshot"]["utxo_muhash"], self.muhash)
        self.assertEqual(
            evidence["bridge_review"]["result"], "zero_relevant_outpoints"
        )
        self.assertEqual(evidence["native_quantum_formats"]["count"], 0)
        self.assertEqual(
            evidence["live_shadow_reconciliation"]["unspent_count"], 3
        )
        self.assertRegex(evidence["evidence_payload_sha256"], r"^[0-9a-f]{64}$")

    def test_offline_production_verifier_authorizes_zero_review_capture(self):
        evidence = self.generate_evidence([])
        authorization = self.verify_evidence(evidence, self.capture_manifest())
        self.assertTrue(authorization["authorized"])
        self.assertEqual(
            authorization["mode"],
            "exact_final_mainnet_witness_inventory",
        )
        self.assertEqual(authorization["target_sha"], SOURCE_SHA)
        self.assertEqual(
            authorization["bridge_review"],
            {
                "result": "zero_relevant_outpoints",
                "count": 0,
                "dispositions_file_sha256": None,
            },
        )

    def test_offline_production_verifier_rejects_stale_or_tampered_capture(self):
        evidence = self.generate_evidence([])
        manifest = self.capture_manifest()
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "capture is stale"
        ):
            self.verify_evidence(
                evidence,
                manifest,
                now=manifest["captured_at_unix"] + 86_401,
            )

        tampered_evidence = copy.deepcopy(evidence)
        tampered_evidence["snapshot"]["height"] += 1
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "payload SHA256 does not match"
        ):
            self.verify_evidence(tampered_evidence, manifest)

        self.rehash_evidence(tampered_evidence)
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "snapshot differs"
        ):
            self.verify_evidence(tampered_evidence, manifest)

        tampered_manifest = copy.deepcopy(manifest)
        tampered_manifest["capture_rpc"]["connections"] = 0
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "connected synchronized exact tip"
        ):
            self.verify_evidence(evidence, tampered_manifest)

    def test_offline_production_verifier_binds_downloaded_binary_identity(self):
        evidence = self.generate_evidence([])
        manifest = self.capture_manifest()
        substituted = copy.deepcopy(evidence["binaries"])
        substituted["blackcoin_cli"]["sha256"] = "f" * 64
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "bundled witness binaries differ"
        ):
            self.verify_evidence(
                evidence, manifest, actual_binaries=substituted,
            )

        wrong_source = copy.deepcopy(evidence)
        wrong_source["binaries"]["blackcoind"]["version"] = (
            "Blackcoin Core version v30.1.1rc1-test\n"
            f"Source commit: {'0' * 40}"
        )
        self.rehash_evidence(wrong_source)
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "blackcoind is not bound"
        ):
            self.verify_evidence(wrong_source, manifest)

    def test_offline_production_verifier_enforces_disposition_paths(self):
        manifest = self.capture_manifest()
        zero_review = self.generate_evidence([])
        zero_review["acceptance"]["dispositions_file_sha256"] = "4" * 64
        self.rehash_evidence(zero_review)
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "disposition-free"
        ):
            self.verify_evidence(zero_review, manifest)

        record = self.record(1, 16, "recognized_direct_quantum")
        disposition = {
            "schema": self.audit.DISPOSITIONS_SCHEMA,
            "source_commit": SOURCE_SHA,
            "network": "main",
            "snapshot": {
                "height": 5_953_262,
                "bestblock": self.bestblock,
                "utxo_muhash": self.muhash,
            },
            "outpoints": {
                f"{record['txid']}:{record['vout']}": {
                    "action": "preserve_locked_pending_protocol_review",
                    "rationale": "Exact-snapshot production review fixture.",
                    "approval_ref": "release-review-1",
                },
            },
        }
        disposition_sha = hashlib.sha256(
            json.dumps(disposition, sort_keys=True).encode("utf-8")
        ).hexdigest()
        nonzero_review = self.generate_evidence(
            [record], dispositions=disposition,
            dispositions_sha256=disposition_sha,
        )
        authorization = self.verify_evidence(nonzero_review, manifest)
        self.assertEqual(authorization["bridge_review"]["count"], 1)
        self.assertEqual(
            authorization["bridge_review"]["dispositions_file_sha256"],
            disposition_sha,
        )

        incomplete = copy.deepcopy(nonzero_review)
        incomplete["acceptance"]["dispositions_file_sha256"] = None
        self.rehash_evidence(incomplete)
        with self.assertRaisesRegex(
            self.verifier.VerificationError, "dispositions are incomplete"
        ):
            self.verify_evidence(incomplete, manifest)

    def test_protected_runner_binds_optional_dispositions(self):
        self.runner.verify_dispositions_input(None, "")
        with self.assertRaisesRegex(
            RuntimeError, "digest was supplied without"
        ):
            self.runner.verify_dispositions_input(None, "1" * 64)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "dispositions.json"
            path.write_text('{"schema": 1}\n', encoding="utf-8")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.runner.verify_dispositions_input(path, digest)
            with self.assertRaisesRegex(RuntimeError, "lowercase hexadecimal"):
                self.runner.verify_dispositions_input(path, "")
            with self.assertRaisesRegex(RuntimeError, "immutable requested digest"):
                self.runner.verify_dispositions_input(path, "0" * 64)

    def test_every_relevant_outpoint_requires_snapshot_bound_disposition(self):
        records = [
            self.record(1, 2, "unknown_or_malformed_witness_program_requires_explicit_review"),
            self.record(2, 15, "recognized_eutxo"),
            self.record(3, 14, "unknown_or_malformed_witness_program_requires_explicit_review"),
            self.record(4, 16, "unknown_or_malformed_witness_program_requires_explicit_review"),
        ]
        inventory = self.audit.collect_inventory(self.rpc(records), page_size=2)
        with self.assertRaisesRegex(self.audit.AuditError, "dispositions file is required"):
            self.audit.apply_dispositions(
                inventory["records"], dispositions=None, source_sha=SOURCE_SHA,
                network="regtest", snapshot=inventory["snapshot"],
            )

        dispositions = {
            "schema": "blackcoin.quantum.witness_bridge_dispositions.v1",
            "source_commit": SOURCE_SHA,
            "network": "main",
            "snapshot": {
                "height": 5_953_262,
                "bestblock": self.bestblock,
                "utxo_muhash": self.muhash,
            },
            "outpoints": {
                f"{record['txid']}:{record['vout']}": {
                    "action": "preserve_locked_pending_protocol_review",
                    "rationale": "Fixture disposition for exact-snapshot acceptance coverage.",
                    "approval_ref": "test-review-1",
                }
                for record in records
            },
        }
        review, native = self.audit.apply_dispositions(
            inventory["records"], dispositions=dispositions,
            source_sha=SOURCE_SHA, network="main",
            snapshot=inventory["snapshot"],
        )
        self.assertEqual(review["result"], "explicit_per_outpoint_dispositions")
        self.assertEqual(review["count"], 4)
        self.assertEqual(native, [])

        dispositions["snapshot"]["bestblock"] = "f" * 64
        with self.assertRaisesRegex(self.audit.AuditError, "stale"):
            self.audit.apply_dispositions(
                inventory["records"], dispositions=dispositions,
                source_sha=SOURCE_SHA, network="main",
                snapshot=inventory["snapshot"],
            )

    def test_pre_migration_native_outputs_require_disposition(self):
        pre_migration = self.record(
            1, 16, "recognized_direct_quantum",
            origin_group="pre_migration_window",
        )
        self.assertEqual(self.audit.review_class(pre_migration), "pre_migration_v16")
        after_migration = self.record(
            2, 16, "recognized_direct_quantum",
            origin_group="migration_or_later",
        )
        self.assertIsNone(self.audit.review_class(after_migration))

    def test_release_evidence_rejects_non_mainnet_identity(self):
        with self.assertRaisesRegex(self.audit.AuditError, "must be generated on mainnet"):
            self.audit.validate_mainnet_identity(
                "regtest",
                {
                    "build": "v30.1.1rc1-test",
                    "source_commit": SOURCE_SHA,
                    "source_dirty": False,
                    "networkactive": False,
                },
                {},
                self.audit.MAINNET_GENESIS_HASH,
                {"height": 5_953_262},
                SOURCE_SHA,
            )

    def test_verifier_rejects_direct_and_negated_identity_overrides(self):
        controlled = self.audit.VerifierOwnedDaemon.CONTROLLED_ARGUMENTS
        for argument in (
            "-chain=regtest", "-regtest=1", "-noregtest=0",
            "-networkactive=1", "-nonetworkactive=0", "-wallet=test.dat",
            "-rpcuser=other", "-rpcpassword=other", "-rpcauth=other",
            "-rpccookiefile=/other/cookie",
        ):
            with self.subTest(argument=argument):
                self.assertIn(self.audit._argument_name(argument), controlled)

    def test_verifier_daemon_and_cli_share_private_cookie(self):
        with tempfile.TemporaryDirectory() as temporary:
            datadir = Path(temporary) / "datadir"
            datadir.mkdir()
            daemon = self.audit.VerifierOwnedDaemon(
                "/candidate/blackcoind", "/candidate/blackcoin-cli",
                datadir, [], startup_timeout=1,
            )
            process = mock.Mock()
            process.poll.return_value = None
            with mock.patch.object(
                self.audit.subprocess, "Popen", return_value=process,
            ) as popen, mock.patch.object(
                self.audit, "_run", return_value="{}",
            ):
                daemon.__enter__()
                command = popen.call_args.args[0]
                daemon_cookie = next(
                    item for item in command if item.startswith("-rpccookiefile=")
                )
                cli_cookie = next(
                    item for item in daemon.cli_options
                    if item.startswith("-rpccookiefile=")
                )
                self.assertEqual(daemon_cookie, cli_cookie)
                cookie_path = Path(daemon_cookie.split("=", 1)[1])
                self.assertEqual(cookie_path.parent, Path(daemon.temporary.name))
                self.assertEqual(cookie_path.parent.stat().st_mode & 0o777, 0o700)
                process.poll.return_value = 0
                daemon.__exit__(None, None, None)

    def test_linux_process_image_binding_hashes_the_running_inode(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / "blackcoind"
            binary.write_bytes(b"exact candidate image")
            process = root / "123"
            process.mkdir()
            (process / "exe").symlink_to(binary)
            expected = hashlib.sha256(binary.read_bytes()).hexdigest()
            identity = self.audit._proc_process_image_identity(
                123, expected, proc_root=root,
            )
            self.assertEqual(identity["mechanism"], "linux_proc_pid_exe")
            self.assertEqual(identity["sha256"], expected)
            with self.assertRaisesRegex(
                self.audit.AuditError, "process image differs"
            ):
                self.audit._proc_process_image_identity(
                    123, "0" * 64, proc_root=root,
                )

    def test_inventory_record_and_aggregate_mismatches_fail_closed(self):
        record = self.record(1, 16, "recognized_direct_quantum")
        malformed = dict(record)
        malformed["scriptPubKey"] = "5f20" + "11" * 32
        with self.assertRaisesRegex(
            self.audit.AuditError, "declared witness version"
        ):
            self.audit.collect_inventory(self.rpc([malformed]), page_size=1)

        original = self.rpc([record])

        def inconsistent(method, *params):
            response = original(method, *params)
            if method == "getquantumwitnessinventory":
                response["current_utxos"]["total"]["amount_atomic"] = "2"
            return response

        with self.assertRaisesRegex(
            self.audit.AuditError, "display and atomic amounts disagree"
        ):
            self.audit.collect_inventory(inconsistent, page_size=1)

    def test_moving_tip_and_incomplete_pagination_fail_closed(self):
        records = [
            self.record(1, 16, "recognized_direct_quantum"),
            self.record(2, 14, "recognized_quantum_cold_stake"),
        ]
        with self.assertRaisesRegex(self.audit.AuditError, "snapshot changed"):
            self.audit.collect_inventory(
                self.rpc(records, moving_page=True), page_size=1
            )
        with self.assertRaisesRegex(self.audit.AuditError, "non-contiguous|non-progressing"):
            self.audit.collect_inventory(
                self.rpc(records, truncate=True), page_size=1
            )


if __name__ == "__main__":
    unittest.main()

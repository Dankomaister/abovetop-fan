# SPDX-FileCopyrightText: 2026 Daniel Hedman
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare built release archives with the reviewed files in MANIFEST.in."""

import argparse
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
import stat
import tarfile
import tomllib
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
PREFIX = PROJECT["name"].replace("-", "_") + "-" + PROJECT["version"]


def reviewed_files():
    files = {}
    for line in (ROOT / "MANIFEST.in").read_text().splitlines():
        terms = line.partition("#")[0].split()
        if not terms or terms == ["global-exclude", "*"]:
            continue
        if terms[0] != "include":
            raise ValueError(f"Expected a literal include directive: {line}")
        for name in terms[1:]:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or any(char in name for char in "*?["):
                raise ValueError(f"Expected a literal relative path: {name}")
            files[name] = (ROOT / path).read_bytes()
    return files


def check_files(actual, expected):
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    changed = {p for p in expected.keys() & actual.keys()
               if expected[p] is not None and actual[p] != expected[p]}
    if missing or extra or changed:
        raise ValueError(f"Missing: {sorted(missing)}\nUnexpected: {sorted(extra)}\n"
                         f"Different from working copy: {sorted(changed)}")


def check_metadata(raw):
    headers = BytesParser().parsebytes(raw, headersonly=True)
    for field, value in (("Name", PROJECT["name"]), ("Version", PROJECT["version"]),
                         ("License-Expression", "GPL-3.0-or-later")):
        if headers[field] != value:
            raise ValueError(f"{field} in package metadata must be {value!r}")
    if sorted(headers.get_all("License-File", [])) != ["LICENSE", "THIRD_PARTY_NOTICES.md"]:
        raise ValueError("Missing or unexpected License-File metadata")


def check_sdist(path, reviewed):
    expected = {**reviewed, "PKG-INFO": None, "setup.cfg": None}
    sources = "src/abovetop_fan.egg-info/SOURCES.txt"
    directories = {parent for name in (*expected, sources) for parent in PurePosixPath(name).parents}
    actual = {}
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            parts = PurePosixPath(member.name).parts
            if not parts or parts[0] != PREFIX or ".." in parts:
                raise ValueError(f"Unexpected sdist path: {member.name}")
            if member.uid or member.gid or {member.uname, member.gname} - {"root", ""}:
                raise ValueError(f"Local account in sdist ownership metadata: {member.name}")
            if member.isdir():
                if PurePosixPath(*parts[1:]) not in directories:
                    raise ValueError(f"Unexpected sdist directory: {member.name}")
                continue
            name = "/".join(parts[1:])
            if not member.isfile() or name in actual:
                raise ValueError(f"Unexpected sdist member: {member.name}")
            actual[name] = archive.extractfile(member).read()
    if sources in actual:
        if set(actual[sources].decode().splitlines()) != reviewed.keys():
            raise ValueError("Unexpected paths in setuptools source inventory")
        expected[sources] = None
    check_files(actual, expected)
    check_metadata(actual["PKG-INFO"])
    return len(actual)


def check_wheel(path, reviewed):
    info = PREFIX + ".dist-info/"
    data = PREFIX + ".data/data/share/"
    expected = {name.removeprefix("src/"): content for name, content in reviewed.items()
                if name.startswith("src/abovetop_fan/")}
    for name in ("METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD"):
        expected[info + name] = None
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        expected[info + "licenses/" + name] = reviewed[name]
    expected[data + "applications/abovetop-fan.desktop"] = reviewed["share/abovetop-fan.desktop"]
    rule = "udev/70-abovetop-fan.rules"
    expected[data + "abovetop-fan/" + rule] = reviewed[rule]
    directories = {parent for name in expected for parent in PurePosixPath(name).parents}
    actual = {}
    with zipfile.ZipFile(path) as archive:
        for entry in archive.infolist():
            if stat.S_ISLNK(entry.external_attr >> 16) or entry.filename in actual:
                raise ValueError(f"Unexpected wheel member: {entry.filename}")
            if entry.is_dir():
                if PurePosixPath(entry.filename) not in directories:
                    raise ValueError(f"Unexpected wheel directory: {entry.filename}")
                continue
            actual[entry.filename] = archive.read(entry)
    check_files(actual, expected)
    check_metadata(actual[info + "METADATA"])
    return len(actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, default=ROOT / "dist", nargs="?")
    directory = parser.parse_args().dist
    reviewed = reviewed_files()
    sdist = directory / (PREFIX + ".tar.gz")
    wheel = directory / (PREFIX + "-py3-none-any.whl")
    if set(directory.iterdir()) != {sdist, wheel}:
        raise SystemExit(f"Expected exactly {sdist.name} and {wheel.name} in {directory}")
    for path, check in ((sdist, check_sdist), (wheel, check_wheel)):
        print(f"{path.name}: {check(path, reviewed)} reviewed files and generated metadata")


if __name__ == "__main__":
    main()

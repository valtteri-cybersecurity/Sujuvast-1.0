"""The hash-locked dependency file of the Aurora DSQL live tools (DSQL-LIVE-02R).

Every line is pinned with one SHA-256, the set of packages is exactly the
measured import closure of devtools.dsql_live_smoke, and every version is
the approved one of requirements.txt or requirements-hashes.txt.
"""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LIVE_FILE = PROJECT_ROOT / "devtools" / "requirements-dsql-live.txt"
HEX_CHARACTERS = "0123456789abcdef"

# The third-party distributions of the measured import closure.
EXPECTED_PACKAGES = (
    "botocore",
    "jmespath",
    "psycopg",
    "psycopg-binary",
    "python-dateutil",
    "python-dotenv",
    "six",
    "typing-extensions",
    "urllib3",
)
# Not in requirements.txt or requirements-hashes.txt: a dependency of
# psycopg, pinned here at the version of the approved environment.
NOT_PINNED_ELSEWHERE = ("psycopg-binary", "typing-extensions")


def requirement_lines(path):
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line == "" or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def parse_pin(line):
    # "name==version --hash=sha256:<hex>" -> (name, version, [hashes])
    parts = line.split()
    name, version = parts[0].split("==")
    hashes = []
    for part in parts[1:]:
        hashes.append(part)
    return name.lower(), version, hashes


def approved_versions():
    versions = {}
    for path in (PROJECT_ROOT / "requirements.txt", PROJECT_ROOT / "requirements-hashes.txt"):
        for line in requirement_lines(path):
            first = line.split()[0]
            if "==" not in first:
                continue
            name, version = first.split("==")
            name = name.lower()
            if "[" in name:
                name = name.split("[")[0]
            versions[name] = version
    return versions


def test_every_line_has_exactly_one_sha256():
    for line in requirement_lines(LIVE_FILE):
        name, version, hashes = parse_pin(line)
        assert len(hashes) == 1, line
        assert hashes[0].startswith("--hash=sha256:"), line
        digest = hashes[0][len("--hash=sha256:"):]
        assert len(digest) == 64, line
        for character in digest:
            assert character in HEX_CHARACTERS, line


def test_the_packages_are_exactly_the_import_closure():
    names = []
    for line in requirement_lines(LIVE_FILE):
        names.append(parse_pin(line)[0])

    assert tuple(sorted(names)) == EXPECTED_PACKAGES


def test_versions_are_the_approved_ones():
    approved = approved_versions()
    for line in requirement_lines(LIVE_FILE):
        name, version, hashes = parse_pin(line)
        if name in NOT_PINNED_ELSEWHERE:
            continue
        assert approved[name] == version, line
    # psycopg-binary must match psycopg
    versions = {}
    for line in requirement_lines(LIVE_FILE):
        name, version, hashes = parse_pin(line)
        versions[name] = version
    assert versions["psycopg-binary"] == versions["psycopg"]


def test_the_botocore_pins_equal_the_production_hash_file():
    production = set()
    for line in requirement_lines(PROJECT_ROOT / "requirements-hashes.txt"):
        production.add(line)
    for line in requirement_lines(LIVE_FILE):
        name = parse_pin(line)[0]
        if name in ("botocore", "jmespath", "python-dateutil", "six", "urllib3"):
            assert line in production, line

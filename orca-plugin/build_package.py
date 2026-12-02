from __future__ import annotations

import argparse
import ast
import base64
import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "filamenthub_plugin.py"
LOCALES = ROOT / "filamenthub_locales"
RELEASE_NOTES_RENDERER = ROOT.parent / "scripts" / "render_plugin_release_notes.py"

# The source carries a localhost default so it can be run against a local contour.
# The wheel must never ship that, so prod_source() forces the prod site URL, which
# also flips the plugin off its dev contour and hides the Log button.
DEV_SITE_DEFAULT = '"http://localhost:3000"'
PROD_SITE_DEFAULT = '"https://filamenthub.ru"'
# The source and the -dev build let FILAMENTHUB_SITE_URL redirect the plugin; the
# production build carries no environment read, so no variable can send sign-in
# and tokens to another server.
ENV_OVERRIDE_DEV = 'SITE_URL_ENV_OVERRIDE = os.environ.get("FILAMENTHUB_SITE_URL", "")'
ENV_OVERRIDE_PROD = 'SITE_URL_ENV_OVERRIDE = ""'
EMBEDDED_UI_COPY_TOKEN = "_EMBEDDED_UI_COPY = {}"
ENTRY_MODULE = "filamenthub_plugin"
# Orca Cloud's automatic code review rates a plugin "Medium risk" when it cannot
# read one of its files whole. The limit is per file, by its unpacked size, not
# by the size of the wheel: the 1.37 MB entry module of 0.3.3 failed, and so
# did a 1.7 MB module inside a 0.45 MB compressed wheel, while a 1.7 MB wheel of
# files under 210 KB each passed. OrcaSlicer/OrcaSlicer#17153 reports a file
# under 1 MB passing. The build refuses a package file above this size.
PACKAGE_FILE_MAX_BYTES = 1_000_000


def _reset_output_dir(path: Path) -> None:
    """Remove stale generated files before staging one release artifact."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def _wheel_record_digest(payload: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest())
    return "sha256=" + digest.rstrip(b"=").decode("ascii")


def _canonical_core_metadata(version: str) -> bytes:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    authors = project.get("authors")
    if not isinstance(authors, list) or len(authors) != 1:
        raise ValueError("The wheel must declare exactly one project author")
    author = authors[0].get("name") if isinstance(authors[0], dict) else None
    fields = {
        "Name": project.get("name"),
        "Summary": project.get("description"),
        "Author": author,
        "Requires-Python": project.get("requires-python"),
    }
    if not all(isinstance(value, str) and value for value in fields.values()):
        raise ValueError("Wheel project metadata is incomplete")
    return (
        "Metadata-Version: 2.4\n"
        f"Name: {fields['Name']}\n"
        f"Version: {version}\n"
        f"Summary: {fields['Summary']}\n"
        f"Author: {fields['Author']}\n"
        f"Requires-Python: {fields['Requires-Python']}\n"
        "\n"
    ).encode("utf-8")


def _canonical_wheel_file() -> bytes:
    return (
        "Wheel-Version: 1.0\n"
        "Generator: filamenthub build_package.py\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n"
        "\n"
    ).encode("utf-8")


def _write_wheel(files: dict[str, bytes], version: str, output_root: Path) -> Path:
    """Write the Hub wheel as one cross-platform, byte-reproducible artifact.

    OrcaSlicer installs the wheel with ``uv pip install --target`` into
    ``__whl_extracted__/filamenthub_plugin/`` and imports the entry module from
    there, so the adapter modules and the locale folder sit next to it on the
    same import path. ``top_level.txt`` names only the entry module, which is
    how OrcaSlicer picks the module to import.
    """
    dist_info = f"filamenthub-{version}.dist-info"
    record_path = f"{dist_info}/RECORD"
    payloads = dict(files)
    payloads[f"{dist_info}/METADATA"] = _canonical_core_metadata(version)
    payloads[f"{dist_info}/WHEEL"] = _canonical_wheel_file()
    payloads[f"{dist_info}/top_level.txt"] = f"{ENTRY_MODULE}\n".encode("ascii")
    rows = [
        [name, _wheel_record_digest(payloads[name]), str(len(payloads[name]))]
        for name in sorted(payloads)
    ]
    rows.append([record_path, "", ""])
    record_buffer = io.StringIO(newline="")
    csv.writer(record_buffer, lineterminator="\n").writerows(rows)
    payloads[record_path] = record_buffer.getvalue().encode("utf-8")

    wheels_out = output_root / "wheels"
    wheels_out.mkdir(parents=True, exist_ok=True)
    wheel_path = wheels_out / f"filamenthub-{version}-py3-none-any.whl"
    temporary = wheel_path.with_suffix(wheel_path.suffix + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
            for name in sorted(payloads):
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_STORED
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, payloads[name])
        temporary.replace(wheel_path)
    finally:
        temporary.unlink(missing_ok=True)
    return wheel_path


def extract_metadata(source: str) -> dict[str, object]:
    lines = source.splitlines()
    try:
        start = lines.index("# /// script")
        end = lines.index("# ///", start + 1)
    except ValueError as exc:
        raise ValueError("PEP 723 metadata block is missing") from exc

    metadata_lines: list[str] = []
    for line in lines[start + 1 : end]:
        if not line.startswith("#"):
            raise ValueError("Every PEP 723 metadata line must be a comment")
        metadata_lines.append(line[2:] if line.startswith("# ") else line[1:])

    metadata = tomllib.loads("\n".join(metadata_lines))
    plugin = metadata.get("tool", {}).get("orcaslicer", {}).get("plugin", {})
    if not isinstance(plugin, dict):
        raise ValueError("[tool.orcaslicer.plugin] metadata is missing")
    if plugin.get("id") != "filamenthub":
        raise ValueError("Plugin id must remain 'filamenthub'")
    version = plugin.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("Plugin version is missing")
    if re.fullmatch(r"\d+\.\d+\.\d+", version) is None:
        raise ValueError("Plugin Hub version must use numeric X.Y.Z format")
    if metadata.get("dependencies") != []:
        raise ValueError("The single-file package must remain dependency-free")
    return metadata


def extract_runtime_version(source: str) -> str:
    module = ast.parse(source, filename=str(SOURCE))
    for node in module.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(target, ast.Name) and target.id == "PLUGIN_VERSION" for target in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    return node.value.value
    raise ValueError("PLUGIN_VERSION constant is missing")


def current_version() -> str:
    """Return the validated source version used to name a local release bundle."""
    source = SOURCE.read_text(encoding="utf-8")
    metadata = extract_metadata(source)
    version = metadata["tool"]["orcaslicer"]["plugin"]["version"]
    runtime_version = extract_runtime_version(source)
    if runtime_version != version:
        raise ValueError(
            f"Metadata version {version!r} does not match PLUGIN_VERSION {runtime_version!r}"
        )
    return version


def default_release_output_root() -> Path:
    """Keep every local candidate in one self-contained versioned directory."""
    return ROOT / "dist" / f"release-{current_version()}"


def _locale_catalog_bytes() -> dict[str, bytes]:
    """Return every validated JSON catalog as LF-normalized file bytes."""
    catalogs: dict[str, bytes] = {}
    for locale_path in sorted(LOCALES.glob("*.json")):
        payload = locale_path.read_bytes().replace(b"\r\n", b"\n")
        data = json.loads(payload.decode("utf-8"))
        if not isinstance(data, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in data.items()
        ):
            raise ValueError(f"invalid locale catalog: {locale_path.name}")
        catalogs[locale_path.stem] = payload
    if "en" not in catalogs:
        raise ValueError("the English locale catalog is missing")
    return catalogs


def single_file_source(source: str) -> str:
    """Merge the adapters and embed the catalogs into one importable file.

    OrcaSlicer imports a local ``.py`` plugin on its own, so the dev build is
    this one file. The wheel ships the same code and catalogs as separate files.
    """
    result = _source_with_bundled_modules(source)
    if result.count(EMBEDDED_UI_COPY_TOKEN) != 1:
        raise ValueError("embedded locale marker is missing or duplicated")
    catalogs = {
        locale: json.loads(payload.decode("utf-8"))
        for locale, payload in _locale_catalog_bytes().items()
    }
    embedded = json.dumps(
        catalogs,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return result.replace(
        EMBEDDED_UI_COPY_TOKEN,
        "_EMBEDDED_UI_COPY = " + embedded,
        1,
    )


# A provider adapter is developed as its own source file and imported by the
# plugin inside a marked block:
#
#     # fh-bundle: filamenthub_flashforge
#     from filamenthub_flashforge import (flashforge_slots, ...)
#     # fh-bundle-end
#
# OrcaSlicer installs a local plugin as one file, so the build replaces each
# block with the adapter's source. The adapter must then behave the same as a
# module and as part of the plugin namespace: definitions only, and no name
# that the plugin or another adapter already binds to something else.
BUNDLE_BLOCK = re.compile(
    r"^# fh-bundle: (?P<name>[a-z_][a-z0-9_]*)\n(?P<imports>.*?)^# fh-bundle-end\n",
    re.MULTILINE | re.DOTALL,
)
BUNDLE_MARKER = "# fh-bundle"


def _module_bindings(module: ast.Module, label: str) -> tuple[set[str], dict[str, str]]:
    """Return the names a module defines and the names its imports bind."""
    defined: set[str] = set()
    imported: dict[str, str] = {}
    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for item in ast.walk(target):
                    if isinstance(item, ast.Name):
                        defined.add(item.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".", 1)[0]
                imported[bound] = alias.name if alias.asname else bound
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise ValueError(f"{label}: relative imports cannot be bundled")
            for alias in node.names:
                imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return defined, imported


def _bundled_module_source(
    name: str,
    import_block: str,
    root: Path,
    taken_names: set[str],
    taken_imports: dict[str, str],
) -> str:
    """Validate one adapter module and return the text that replaces its block."""
    label = f"{name}.py"
    try:
        request = ast.parse(import_block).body
    except SyntaxError as exc:
        raise ValueError(f"{label}: the bundle block is not valid Python") from exc
    if (
        len(request) != 1
        or not isinstance(request[0], ast.ImportFrom)
        or request[0].module != name
        or request[0].level
        or any(alias.asname or alias.name == "*" for alias in request[0].names)
    ):
        raise ValueError(f"{label}: the bundle block must be one 'from {name} import ...'")
    requested = {alias.name for alias in request[0].names}

    source = (root / label).read_text(encoding="utf-8")
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    module = ast.parse(source, filename=label)
    for index, node in enumerate(module.body):
        docstring = (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )
        if not docstring and not isinstance(node, (
            ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign,
        )):
            raise ValueError(f"{label}: line {node.lineno} is not a plain definition")
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            # A future import would change how the surrounding plugin compiles.
            raise ValueError(f"{label}: __future__ imports cannot be bundled")
    defined, imported = _module_bindings(module, label)
    if imported.keys() & {"orca", "filamenthub_plugin"}:
        raise ValueError(f"{label}: an adapter module cannot import the host or the plugin")
    missing = requested - defined
    if missing:
        raise ValueError(f"{label}: does not define {sorted(missing)}")
    # Once merged, every public name of the module is a plugin global. Importing
    # all of them keeps the plugin's namespace the same before and after the merge.
    unlisted = {name for name in defined if not name.startswith("_")} - requested
    if unlisted:
        raise ValueError(f"{label}: the bundle block must also import {sorted(unlisted)}")
    clashes = defined & (taken_names | taken_imports.keys())
    clashes |= imported.keys() & taken_names
    clashes |= {
        bound for bound, target in imported.items()
        if taken_imports.get(bound, target) != target
    }
    if clashes:
        raise ValueError(f"{label}: names already used by the plugin: {sorted(clashes)}")
    taken_names |= defined
    taken_imports.update(imported)
    return (
        f"# ---- bundled from {label} ----\n"
        f"{source.rstrip()}\n"
        f"# ---- end of {label} ----\n"
    )


def _source_with_bundled_modules(source: str, root: Path = ROOT) -> str:
    """Merge every adapter module into the one installable plugin file."""
    result = source.replace("\r\n", "\n").replace("\r", "\n")
    remainder = BUNDLE_BLOCK.sub("", result)
    if BUNDLE_MARKER in remainder:
        raise ValueError("unterminated or malformed fh-bundle block")
    taken_names, taken_imports = _module_bindings(
        ast.parse(remainder, filename="filamenthub_plugin.py"), "filamenthub_plugin.py"
    )
    return BUNDLE_BLOCK.sub(
        lambda match: _bundled_module_source(
            match["name"], match["imports"], root, taken_names, taken_imports
        ),
        result,
    )


def bundled_module_names(source: str) -> list[str]:
    """Return the adapter modules the plugin imports through fh-bundle blocks."""
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    names = [match["name"] for match in BUNDLE_BLOCK.finditer(normalized)]
    if len(names) != len(set(names)):
        raise ValueError("an adapter module is bundled twice")
    return names


# OrcaSlicer lists plugins by this header name, so the dev build says so there.
PROD_NAME_LINE = '# name = "FilamentHub"\n'
DEV_NAME_LINE = '# name = "FilamentHub (dev)"\n'


def dev_source(source: str) -> str:
    """Return a localhost-default single file with all UI catalogs embedded."""
    if DEV_SITE_DEFAULT not in source:
        raise ValueError("dev SITE_URL default not found")
    if ENV_OVERRIDE_DEV not in source:
        raise ValueError("dev SITE_URL environment override not found")
    if source.count(PROD_NAME_LINE) != 1:
        raise ValueError("plugin name header not found")
    result = single_file_source(source.replace(PROD_NAME_LINE, DEV_NAME_LINE))
    ast.parse(result, filename="filamenthub_plugin.py[dev]")
    return result


def prod_source(source: str) -> str:
    """Return the entry module with the prod site URL forced. Raises if the input
    is not the expected dev source, so an unnormalized wheel can never ship silently.

    The release source is also normalized to LF for reproducible packages across
    build platforms. Its fh-bundle blocks stay ordinary imports of the adapter
    modules shipped next to it.
    """
    if DEV_SITE_DEFAULT not in source:
        raise ValueError("dev SITE_URL default not found — cannot force the prod URL")
    if source.count(ENV_OVERRIDE_DEV) != 1:
        raise ValueError("SITE_URL environment override not found — cannot remove it")
    result = source.replace("\r\n", "\n").replace("\r", "\n")
    result = result.replace(DEV_SITE_DEFAULT, PROD_SITE_DEFAULT)
    result = result.replace(ENV_OVERRIDE_DEV, ENV_OVERRIDE_PROD)
    if result.count(EMBEDDED_UI_COPY_TOKEN) != 1:
        raise ValueError("embedded locale marker is missing or duplicated")
    ast.parse(result, filename="filamenthub_plugin.py[prod]")
    # The adapters must still merge cleanly: the dev build is that merged file.
    _source_with_bundled_modules(result)
    return result


def package_files(source: str) -> dict[str, bytes]:
    """Return every file of the release package by its path inside the package.

    The entry module stays small enough for Orca Cloud's code review to read:
    the adapter modules and the locale catalogs ship as their own files.
    """
    files = {f"{ENTRY_MODULE}.py": prod_source(source).encode("utf-8")}
    for name in bundled_module_names(source):
        if not name.startswith("filamenthub_") or name == ENTRY_MODULE:
            raise ValueError(f"unexpected adapter module name: {name}")
        adapter = (ROOT / f"{name}.py").read_text(encoding="utf-8")
        files[f"{name}.py"] = (
            adapter.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
        )
    for locale, payload in _locale_catalog_bytes().items():
        files[f"{LOCALES.name}/{locale}.json"] = payload
    for name, payload in files.items():
        if not name.endswith(".py"):
            continue
        text = payload.decode("utf-8")
        ast.parse(text, filename=name)
        if DEV_SITE_DEFAULT in text:
            raise ValueError(f"{name} still contains a dev token: {DEV_SITE_DEFAULT!r}")
        if "os.environ" in text or "getenv" in text:
            raise ValueError(f"{name} still reads the environment")
    for name, payload in files.items():
        if len(payload) > PACKAGE_FILE_MAX_BYTES:
            raise ValueError(
                f"{name} is {len(payload)} bytes, above the {PACKAGE_FILE_MAX_BYTES} "
                "bytes Orca Cloud's review is known to read. Move self-contained code "
                "into an adapter module."
            )
    return files


def _validated_source() -> tuple[str, dict[str, object], str]:
    """Read the plugin source and check its metadata and runtime versions agree."""
    source = SOURCE.read_text(encoding="utf-8")
    ast.parse(source, filename=str(SOURCE))
    metadata = extract_metadata(source)
    version = metadata["tool"]["orcaslicer"]["plugin"]["version"]
    runtime_version = extract_runtime_version(source)
    if runtime_version != version:
        raise ValueError(
            f"Metadata version {version!r} does not match PLUGIN_VERSION {runtime_version!r}"
        )
    return source, metadata, version


def build_dev(output_root: Path) -> Path:
    """Stage the localhost-default, translation-complete single-file plugin."""
    source, _metadata, version = _validated_source()
    dev_dir = output_root / f"filamenthub-{version}-dev"
    _reset_output_dir(dev_dir)
    dev_path = dev_dir / f"{ENTRY_MODULE}.py"
    dev_path.write_text(dev_source(source), encoding="utf-8", newline="\n")
    return dev_path


def build(output_root: Path, wheel: bool = True) -> Path:
    """Stage the release package folder and, by default, the Hub wheel."""
    source, metadata, version = _validated_source()
    plugin = metadata["tool"]["orcaslicer"]["plugin"]
    files = package_files(source)

    package_dir = output_root / f"filamenthub-{version}"
    _reset_output_dir(package_dir)
    for name, payload in sorted(files.items()):
        target = package_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    package_path = package_dir / f"{ENTRY_MODULE}.py"

    digest = hashlib.sha256(files[package_path.name]).hexdigest()
    (package_dir / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256(payload).hexdigest()}  {name}\n"
            for name, payload in sorted(files.items())
        ),
        encoding="utf-8",
        newline="\n",
    )
    (package_dir / "package-metadata.json").write_text(
        json.dumps(
            {
                "id": plugin["id"],
                "name": plugin["name"],
                "description": plugin["description"],
                "author": plugin["author"],
                "version": version,
                "network": plugin.get("network", []),
                "requires_python": metadata.get("requires-python"),
                "dependencies": metadata.get("dependencies"),
                "entry_file": package_path.name,
                "sha256": digest,
                "modules": bundled_module_names(source),
                "locales": sorted(
                    Path(name).stem for name in files if name.startswith(f"{LOCALES.name}/")
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    if wheel:
        wheel_path = _write_wheel(files, version, output_root)
        print(wheel_path)
    return package_dir


def build_all(output_root: Path, wheel: bool = True) -> tuple[Path, Path]:
    """Stage production and development artifacts from the same source revision."""
    package_dir = build(output_root, wheel=wheel)
    dev_path = build_dev(output_root)

    prod_entry = (package_dir / f"{ENTRY_MODULE}.py").read_text(encoding="utf-8")
    dev_source_text = dev_path.read_text(encoding="utf-8")
    normalized_dev = dev_source_text.replace(DEV_SITE_DEFAULT, PROD_SITE_DEFAULT)
    normalized_dev = normalized_dev.replace(ENV_OVERRIDE_DEV, ENV_OVERRIDE_PROD)
    normalized_dev = normalized_dev.replace(DEV_NAME_LINE, PROD_NAME_LINE)
    if normalized_dev != single_file_source(prod_entry):
        raise ValueError("dev and prod plugin artifacts diverged beyond the site URL")
    return package_dir, dev_path


def stage_release_metadata(output_root: Path, wheel_path: Path) -> tuple[Path, Path]:
    """Write the canonical notes and checksum next to one local candidate."""
    notes_path = output_root / "RELEASE_NOTES.md"
    subprocess.run(
        [
            sys.executable,
            str(RELEASE_NOTES_RENDERER),
            "--component",
            "orca",
            "--output",
            str(notes_path),
        ],
        cwd=ROOT.parent,
        check=True,
    )
    relative_wheel = wheel_path.relative_to(output_root).as_posix()
    digest = hashlib.sha256(wheel_path.read_bytes()).hexdigest()
    checksum_path = output_root / "SHA256SUMS"
    checksum_path.write_text(
        f"{digest}  {relative_wheel}\n",
        encoding="utf-8",
        newline="\n",
    )
    return notes_path, checksum_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the FilamentHub OrcaSlicer plugin package")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=(
            "Output root (default: "
            "orca-plugin/dist/release-<current-version>)"
        ),
    )
    parser.add_argument(
        "--no-wheel",
        action="store_true",
        help="Only stage the prod-normalized package; skip building the wheel",
    )
    parser.add_argument(
        "--dev-source",
        action="store_true",
        help=(
            "Compatibility alias: stage the matching dev and prod artifacts "
            "from one source revision"
        ),
    )
    args = parser.parse_args()
    version = current_version()
    default_output = args.output is None
    output_root = (
        default_release_output_root()
        if default_output
        else args.output.resolve()
    )
    if default_output:
        _reset_output_dir(output_root)
    package_dir, dev_path = build_all(
        output_root,
        wheel=not args.no_wheel,
    )
    if not args.no_wheel:
        wheel_path = output_root / "wheels" / f"filamenthub-{version}-py3-none-any.whl"
        notes_path, checksum_path = stage_release_metadata(output_root, wheel_path)
        print(notes_path)
        print(checksum_path)
    print(package_dir)
    print(dev_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

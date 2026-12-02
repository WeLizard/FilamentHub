"""Plugin package and release artifact contracts."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from .filamenthub_plugin_test_support import (
    base64,
    BUILD_PATH,
    csv,
    hashlib,
    io,
    json,
    _load_module,
    PLUGIN_ROOT,
    zipfile,
)


# Orca Cloud's code review rated 0.3.3 "Medium risk" because it could not read
# its 1.37 MB entry module. The entry module must stay well below that.
ENTRY_MODULE_LIMIT = 1_000_000


def _isolated_plugin_import(monkeypatch, directory, name):
    """Import the entry module from ``directory`` the way OrcaSlicer does: that
    folder on sys.path and neither the source folder nor cached adapters."""
    kept = [
        entry for entry in sys.path
        if Path(entry or ".").resolve() != PLUGIN_ROOT.resolve()
    ]
    monkeypatch.setattr(sys, "path", [str(directory), *kept])
    for module_name in list(sys.modules):
        if module_name.startswith("filamenthub_") and module_name != name:
            if getattr(sys.modules[module_name], "__file__", None):
                monkeypatch.delitem(sys.modules, module_name)
    return _load_module(Path(directory) / "filamenthub_plugin.py", name)


def _assert_loaded_from(module, directory):
    directory = Path(directory).resolve()
    assert Path(module.__file__).resolve().parent == directory
    adapter = sys.modules[module.flashforge_slots.__module__]
    assert adapter.__name__ == "filamenthub_flashforge"
    assert Path(adapter.__file__).resolve().parent == directory
    assert module._EMBEDDED_UI_COPY == {}
    assert set(module.UI_COPY) == set(module.ORCA_UI_LOCALES)
    assert module.UI_COPY["ru"]["catalog"] == "Каталог"
    assert module.UI_COPY["de"]["catalog"] == "Katalog"


def test_build_packages_locale_catalogs_and_checksums(
    plugin_module, monkeypatch, tmp_path
):
    builder = _load_module(BUILD_PATH, "filamenthub_build_package_test")
    locale_source = tmp_path / "locale-source" / "filamenthub_locales"
    locale_source.mkdir(parents=True)
    for source_path in builder.LOCALES.glob("*.json"):
        (locale_source / source_path.name).write_bytes(source_path.read_bytes())
    cache_dir = locale_source / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "catalog.cpython-313.pyc").write_bytes(b"stale")
    (locale_source / "catalog.pyc").write_bytes(b"stale")
    (locale_source / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(builder, "LOCALES", locale_source)

    stale_package = tmp_path / f"filamenthub-{plugin_module.PLUGIN_VERSION}"
    (stale_package / "__pycache__").mkdir(parents=True)
    (stale_package / "__pycache__" / "plugin.pyc").write_bytes(b"stale")
    (stale_package / "stale.txt").write_text("stale", encoding="utf-8")
    package_dir = builder.build(tmp_path)
    package = package_dir / "filamenthub_plugin.py"
    metadata = json.loads((package_dir / "package-metadata.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    assert metadata["version"] == plugin_module.PLUGIN_VERSION
    assert metadata["network"] == [
        "filamenthub.ru", "filamenthub.club",
    ]
    assert metadata["sha256"] == digest
    expected_locales = sorted(plugin_module.ORCA_UI_LOCALES)
    assert metadata["locales"] == expected_locales
    adapters = metadata["modules"]
    assert "filamenthub_flashforge" in adapters and "filamenthub_moonraker" in adapters
    expected_files = {"filamenthub_plugin.py"}
    expected_files |= {f"{name}.py" for name in adapters}
    expected_files |= {f"filamenthub_locales/{locale}.json" for locale in expected_locales}
    staged = {
        path.relative_to(package_dir).as_posix()
        for path in package_dir.rglob("*") if path.is_file()
    }
    assert staged == expected_files | {"SHA256SUMS", "package-metadata.json"}
    checksums = (package_dir / "SHA256SUMS").read_text(encoding="utf-8")
    assert checksums == "".join(
        f"{hashlib.sha256((package_dir / name).read_bytes()).hexdigest()}  {name}\n"
        for name in sorted(expected_files)
    )
    assert not (package_dir / "stale.txt").exists()

    wheel = tmp_path / "wheels" / (
        f"filamenthub-{plugin_module.PLUGIN_VERSION}-py3-none-any.whl"
    )
    dist_info = f"filamenthub-{plugin_module.PLUGIN_VERSION}.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        wheel_files = {name: archive.read(name) for name in expected_files}
        wheel_source = wheel_files["filamenthub_plugin.py"]
        metadata_path = f"{dist_info}/METADATA"
        metadata_bytes = archive.read(metadata_path)
        record_rows = list(csv.reader(io.StringIO(
            archive.read(f"{dist_info}/RECORD").decode("utf-8"),
            newline="",
        )))
        top_level = archive.read(f"{dist_info}/top_level.txt")
        wheel_metadata = archive.read(f"{dist_info}/WHEEL")
        compression_types = {entry.compress_type for entry in archive.infolist()}
        timestamps = {entry.date_time for entry in archive.infolist()}
    assert names == expected_files | {
        f"{dist_info}/{name}" for name in ("METADATA", "WHEEL", "top_level.txt", "RECORD")
    }
    assert {row[0] for row in record_rows} == names
    for name, payload in wheel_files.items():
        assert payload == (package_dir / name).read_bytes()
        assert b"\r" not in payload
        if name.endswith(".py"):
            assert b"os.environ" not in payload and b"getenv" not in payload
            assert b"http://localhost:3000" not in payload
    assert len(wheel_source) < ENTRY_MODULE_LIMIT
    assert all(len(payload) < ENTRY_MODULE_LIMIT for payload in wheel_files.values())
    assert builder.PACKAGE_FILE_MAX_BYTES <= ENTRY_MODULE_LIMIT
    assert b"_EMBEDDED_UI_COPY = {}" in wheel_source
    assert b"# fh-bundle: filamenthub_flashforge\nfrom filamenthub_flashforge import" in wheel_source
    assert b'SITE_URL_ENV_OVERRIDE = ""' in wheel_source
    assert b'(SITE_URL_ENV_OVERRIDE or "https://filamenthub.ru")' in wheel_source
    assert b'"server": "ru",' in wheel_source
    assert b"\r" not in metadata_bytes
    metadata_row = next(row for row in record_rows if row[0] == metadata_path)
    expected_metadata_digest = base64.urlsafe_b64encode(
        hashlib.sha256(metadata_bytes).digest()
    ).rstrip(b"=").decode("ascii")
    assert metadata_row[1] == f"sha256={expected_metadata_digest}"
    assert metadata_row[2] == str(len(metadata_bytes))
    assert top_level == b"filamenthub_plugin\n"
    assert b"Generator: filamenthub build_package.py\n" in wheel_metadata
    assert compression_types == {zipfile.ZIP_STORED}
    assert timestamps == {(1980, 1, 1, 0, 0, 0)}

    second_root = tmp_path / "second-build"
    builder.build(second_root)
    second_wheel = second_root / "wheels" / wheel.name
    assert second_wheel.read_bytes() == wheel.read_bytes()

    standalone = _isolated_plugin_import(
        monkeypatch, package_dir, "filamenthub_package_smoke"
    )
    _assert_loaded_from(standalone, package_dir)


def test_installed_wheel_loads_without_the_source_folder(
    plugin_module, monkeypatch, tmp_path
):
    """Install the wheel the way OrcaSlicer does and import it from there."""
    builder = _load_module(BUILD_PATH, "filamenthub_install_build_test")
    builder.build(tmp_path / "build")
    wheel = tmp_path / "build" / "wheels" / (
        f"filamenthub-{plugin_module.PLUGIN_VERSION}-py3-none-any.whl"
    )
    target = tmp_path / "orca_plugins" / "filamenthub" / "__whl_extracted__" / "filamenthub_plugin"
    uv = shutil.which("uv")
    if uv:
        command = [uv, "--no-config", "pip", "install", "--python", sys.executable,
                   "--no-deps", "--no-index", "--no-cache", "--link-mode", "copy"]
    else:
        command = [sys.executable, "-m", "pip", "install", "--no-deps", "--no-index"]
    subprocess.run([*command, "--target", str(target), str(wheel)], check=True)

    assert (target / "filamenthub_plugin.py").stat().st_size < ENTRY_MODULE_LIMIT
    assert (target / "filamenthub_locales" / "ru.json").is_file()
    assert (target / "filamenthub_flashforge.py").is_file()
    plugin = _isolated_plugin_import(monkeypatch, target, "filamenthub_installed_smoke")
    _assert_loaded_from(plugin, target)
    assert plugin.PLUGIN_DIR.endswith("orca_plugins/filamenthub")
    assert plugin.SITE_URL == "https://filamenthub.ru"


def test_dev_build_is_single_file_with_localhost_and_embedded_locales(plugin_module, tmp_path):
    builder = _load_module(BUILD_PATH, "filamenthub_dev_build_package_test")
    dev_dir = tmp_path / f"filamenthub-{plugin_module.PLUGIN_VERSION}-dev"
    dev_dir.mkdir()
    (dev_dir / "stale.txt").write_text("stale", encoding="utf-8")

    dev_plugin = builder.build_dev(tmp_path)
    source = dev_plugin.read_text(encoding="utf-8")

    assert not (dev_dir / "stale.txt").exists()
    assert 'SITE_URL_ENV_OVERRIDE = os.environ.get("FILAMENTHUB_SITE_URL", "")' in source
    assert '(SITE_URL_ENV_OVERRIDE or "http://localhost:3000")' in source
    assert "_EMBEDDED_UI_COPY = {}" not in source
    standalone_module = _load_module(dev_plugin, "filamenthub_dev_standalone_smoke")
    assert standalone_module.DEV_CONTOUR is True
    # Adapter modules are merged into the one installable file, not imported.
    assert "fh-bundle" not in source and "import filamenthub_" not in source
    assert standalone_module.flashforge_slots.__module__ == standalone_module.__name__
    assert standalone_module.UI_COPY["ru"]["catalog"] == "Каталог"
    standalone_module._CACHED_UI_LANGUAGE = "ru"
    assert standalone_module.ui_text(
        "syncComplete",
        summary=standalone_module.ui_text("summaryCurrent", count=4),
        note="",
    ).strip() == "Синхронизация завершена: актуальны: 4."

def test_combined_build_keeps_dev_and_prod_in_parity(plugin_module, tmp_path):
    builder = _load_module(BUILD_PATH, "filamenthub_combined_build_package_test")

    package_dir, dev_plugin = builder.build_all(tmp_path, wheel=False)
    prod_entry = (package_dir / "filamenthub_plugin.py").read_text(encoding="utf-8")
    # The wheel ships adapters and catalogs as files; merged, it is the dev file.
    prod_source = builder.single_file_source(prod_entry)
    dev_source = dev_plugin.read_text(encoding="utf-8")

    assert package_dir.name == f"filamenthub-{plugin_module.PLUGIN_VERSION}"
    assert dev_plugin.parent.name == f"filamenthub-{plugin_module.PLUGIN_VERSION}-dev"
    assert dev_source.count(builder.DEV_NAME_LINE) == 1
    assert prod_source.count(builder.PROD_NAME_LINE) == 1
    assert (
        dev_source.replace(builder.DEV_SITE_DEFAULT, builder.PROD_SITE_DEFAULT)
        .replace(builder.ENV_OVERRIDE_DEV, builder.ENV_OVERRIDE_PROD)
        .replace(builder.DEV_NAME_LINE, builder.PROD_NAME_LINE)
        == prod_source
    )
    assert "os.environ" not in prod_source and "getenv" not in prod_source


def test_prod_build_ignores_the_environment_and_keeps_the_server_choice(
    plugin_module, monkeypatch, tmp_path
):
    builder = _load_module(BUILD_PATH, "filamenthub_env_build_package_test")
    package_dir, dev_plugin = builder.build_all(tmp_path, wheel=False)
    monkeypatch.setenv("FILAMENTHUB_SITE_URL", "https://attacker.example")

    prod = _load_module(package_dir / "filamenthub_plugin.py", "filamenthub_prod_env_smoke")
    assert prod.SITE_URL == "https://filamenthub.ru"
    assert prod.DEV_CONTOUR is False
    prod.apply_plugin_settings({**prod.PLUGIN_SETTINGS_DEFAULTS, "server": "club"}, apply_server=True)
    assert prod.SITE_URL == "https://filamenthub.club"
    assert prod.API_BASE == "https://filamenthub.club/api/v1"

    dev = _load_module(dev_plugin, "filamenthub_dev_env_smoke")
    assert dev.SITE_URL == "https://attacker.example"
    dev.apply_plugin_settings({**dev.PLUGIN_SETTINGS_DEFAULTS, "server": "club"}, apply_server=True)
    assert dev.SITE_URL == "https://attacker.example"

def test_default_build_output_is_one_versioned_release_bundle(
    plugin_module, monkeypatch, tmp_path
):
    builder = _load_module(BUILD_PATH, "filamenthub_default_output_test")
    monkeypatch.setattr(builder, "ROOT", tmp_path / "orca-plugin")

    assert builder.default_release_output_root() == (
        tmp_path
        / "orca-plugin"
        / "dist"
        / f"release-{plugin_module.PLUGIN_VERSION}"
    )

def test_release_bundle_metadata_covers_exact_wheel(plugin_module, tmp_path):
    builder = _load_module(BUILD_PATH, "filamenthub_release_metadata_test")
    output_root = tmp_path / f"release-{plugin_module.PLUGIN_VERSION}"
    wheel_path = output_root / "wheels" / (
        f"filamenthub-{plugin_module.PLUGIN_VERSION}-py3-none-any.whl"
    )
    wheel_path.parent.mkdir(parents=True)
    wheel_path.write_bytes(b"owner-test-candidate")

    notes_path, checksum_path = builder.stage_release_metadata(
        output_root, wheel_path
    )

    assert notes_path.read_text(encoding="utf-8").startswith(
        f"## FilamentHub for OrcaSlicer {plugin_module.PLUGIN_VERSION}\n"
    )
    expected_digest = hashlib.sha256(wheel_path.read_bytes()).hexdigest()
    assert checksum_path.read_text(encoding="utf-8") == (
        f"{expected_digest}  wheels/{wheel_path.name}\n"
    )

def test_adapter_bundling_refuses_what_would_change_the_plugin(tmp_path):
    builder = _load_module(BUILD_PATH, "filamenthub_bundle_rules_test")
    plugin = (
        "import re\n"
        "TIMEOUT = 5\n"
        "# fh-bundle: adapter\n"
        "from adapter import read\n"
        "# fh-bundle-end\n"
    )

    def bundle(adapter_source):
        (tmp_path / "adapter.py").write_text(adapter_source, encoding="utf-8")
        return builder._source_with_bundled_modules(plugin, root=tmp_path)

    merged = bundle("import re\n\ndef read():\n    return re.escape('x')\n")
    assert "def read():" in merged and "from adapter import" not in merged
    for refused in (
        "TIMEOUT = 9\n\ndef read():\n    return TIMEOUT\n",  # rebinds a plugin name
        "import json as re\n\ndef read():\n    return re\n",  # rebinds a plugin import
        "def other():\n    return 1\n",  # does not define what the plugin imports
        "def read():\n    return 1\n\ndef also():\n    return 2\n",  # a public name left unimported
        "def read():\n    return 1\n\nread()\n",  # runs code at import time
        "from __future__ import annotations\n\ndef read():\n    return 1\n",
    ):
        with pytest.raises(ValueError):
            bundle(refused)

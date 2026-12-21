"""A preset imported without an account survives the first signed-in sync."""

import json

from .filamenthub_plugin_test_support import PLUGIN_ROOT

CONTRACT = json.loads(
    (PLUGIN_ROOT.parent / "contracts" / "plugin-bridge.json").read_text(encoding="utf-8")
)["preset_import"]

PROFILE = {
    "name": "Anon PLA",
    "inherits": "fdm_filament_common",
    "filament_type": ["PLA"],
    "filament_vendor": ["Anon Brand"],
}

PREFERENCES = {
    "available": True,
    "auto_import_local_presets": False,
    "sync_printer_endpoints": False,
    "allow_filament_presets_import": True,
    "allow_filament_presets_export": True,
    "allow_printer_profiles_import": True,
    "allow_printer_profiles_export": True,
    "allow_print_profiles_import": True,
    "allow_print_profiles_export": True,
}


class FakeSite:
    """The FilamentHub API as the plugin sees it, with one account library."""

    def __init__(self, published=(10,)):
        self.published = set(published)
        self.library = {}  # preset id -> sync flag
        self.signed_in_status = 200  # 403 while legal acceptance is pending
        self.requests = []

    def get(self, path, token=None, **kwargs):
        self.requests.append(("GET", path, token))
        if path == "/auth/my-presets":
            if self.signed_in_status != 200:
                return self.signed_in_status, b"{}"
            items = [
                {"id": pid, "name": "Anon PLA", "updated_at": "2026-12-21"}
                for pid, sync in self.library.items() if sync
            ]
            return 200, json.dumps({"items": items}).encode("utf-8")
        pid = int(path.split("/")[2])
        if pid not in self.published:
            return 404, b"{}"
        if path.endswith(".json"):
            return 200, json.dumps({**PROFILE, "bundle_id": "filamenthub:%d" % pid}).encode("utf-8")
        return 200, ("sync_info = filamenthub:preset:%d\n" % pid).encode("utf-8")

    def post(self, path, token, payload):
        self.requests.append(("POST", path, token))
        if self.signed_in_status != 200:
            return self.signed_in_status, b"{}"
        pid = payload["preset_id"]
        if pid not in self.published:
            return 404, b"{}"
        self.library.setdefault(pid, payload["sync"])
        return 201, json.dumps({"preset_id": pid, "sync": self.library[pid]}).encode("utf-8")

    def patch(self, path, token):
        self.requests.append(("PATCH", path, token))
        pid = int(path.split("/")[2])
        self.library[pid] = True
        return 200, json.dumps({"preset_id": pid, "sync": True}).encode("utf-8")


def _environment(plugin_module, monkeypatch, tmp_path, site):
    live = tmp_path / "live"
    live.mkdir()
    state = {}
    delivered = []
    monkeypatch.setattr(plugin_module, "user_filament_dir", lambda: str(live))
    monkeypatch.setattr(plugin_module, "ensure_bundle_metadata", lambda: None)
    monkeypatch.setattr(plugin_module, "confirm_user_preset_folder", lambda: None)
    monkeypatch.setattr(plugin_module, "refresh_user_preset_folder", lambda: None)
    monkeypatch.setattr(plugin_module, "reload_managed_local_bundle_if_available", lambda: True)
    monkeypatch.setattr(
        plugin_module,
        "profile_identity_registry_path",
        lambda: str(tmp_path / "private" / "profile_identity.json"),
    )
    monkeypatch.setattr(plugin_module, "load_sync_state", lambda: state)
    monkeypatch.setattr(plugin_module, "save_sync_state", lambda value: None)
    monkeypatch.setattr(plugin_module, "http_get", site.get)
    monkeypatch.setattr(plugin_module, "http_post_json", site.post)
    monkeypatch.setattr(plugin_module, "http_patch", site.patch)
    monkeypatch.setattr(plugin_module, "_sync_preferences", lambda token: dict(PREFERENCES))
    monkeypatch.setattr(plugin_module, "push_user_profiles", lambda *args, **kwargs: (0, 0))
    monkeypatch.setattr(
        plugin_module, "send_printer_observations", lambda *args, **kwargs: (None, {})
    )
    monkeypatch.setattr(plugin_module, "sync_happy_hare_topologies", lambda *args: None)
    monkeypatch.setattr(plugin_module.BACKGROUND_WORKER, "submit", lambda job, *args: job(*args))

    catalog = plugin_module.FilamentHubCatalog()
    monkeypatch.setattr(catalog, "_known_filament_preset_names", lambda: {"fdm_filament_common"})
    monkeypatch.setattr(
        catalog, "_deliver", lambda message_type, **data: delivered.append((message_type, data))
    )
    return catalog, live, delivered


def _import(catalog, preset_id):
    catalog._import_preset_signed_out(
        {"type": "import-preset", "requestId": "import-%d" % preset_id, "presetId": preset_id}
    )


def _sync(catalog):
    catalog._do_sync("token", set(), announce=False, source_instance_id="fixture")


def _managed_ids(plugin_module, live):
    return set(plugin_module.scan_local_fh_presets(str(live)))


def test_signed_out_import_downloads_without_a_token_into_the_filamenthub_group(
    plugin_module, monkeypatch, tmp_path
):
    site = FakeSite()
    catalog, live, delivered = _environment(plugin_module, monkeypatch, tmp_path, site)

    _import(catalog, 10)

    assert _managed_ids(plugin_module, live) == {10}
    assert all(token is None for _, _, token in site.requests)
    message_type, message = delivered[-1]
    assert message_type == CONTRACT["response"]["type"]
    assert set(message) == set(CONTRACT["response"]["fields"])
    assert set(message["result"]) == set(CONTRACT["response"]["success_fields"])
    assert message["result"]["ok"] is True
    assert "signed-out-preset-import-v1" in plugin_module.PLUGIN_CAPABILITIES
    assert plugin_module.load_signed_out_imports() == {10: "pending"}


def test_unpublished_preset_is_reported_and_nothing_is_written(
    plugin_module, monkeypatch, tmp_path
):
    site = FakeSite(published=())
    catalog, live, delivered = _environment(plugin_module, monkeypatch, tmp_path, site)

    _import(catalog, 10)

    assert _managed_ids(plugin_module, live) == set()
    assert delivered[-1][1]["result"] == {"ok": False, "code": "not_found"}
    assert "not_found" in CONTRACT["response"]["failure_codes"]
    assert plugin_module.load_signed_out_imports() == {}


def test_sign_up_keeps_imported_presets_and_adds_them_to_the_library(
    plugin_module, monkeypatch, tmp_path
):
    site = FakeSite(published=(10, 11))
    catalog, live, _ = _environment(plugin_module, monkeypatch, tmp_path, site)
    _import(catalog, 10)
    _import(catalog, 11)

    # Registered, terms not accepted yet: the site refuses, nothing is removed.
    site.signed_in_status = 403
    _sync(catalog)
    assert _managed_ids(plugin_module, live) == {10, 11}
    assert plugin_module.load_signed_out_imports() == {10: "pending", 11: "pending"}

    # Terms accepted: the presets join the library and stay in Orca.
    site.signed_in_status = 200
    _sync(catalog)
    assert site.library == {10: True, 11: True}
    assert _managed_ids(plugin_module, live) == {10, 11}
    assert plugin_module.load_signed_out_imports() == {}


def test_library_entry_with_sync_off_is_switched_on(plugin_module, monkeypatch, tmp_path):
    site = FakeSite()
    site.library[10] = False
    catalog, live, _ = _environment(plugin_module, monkeypatch, tmp_path, site)
    _import(catalog, 10)

    _sync(catalog)

    assert site.library == {10: True}
    assert ("PATCH", "/saved-presets/10/sync?sync=true", "token") in site.requests
    assert _managed_ids(plugin_module, live) == {10}


def test_preset_unpublished_before_sign_in_keeps_its_file(plugin_module, monkeypatch, tmp_path):
    site = FakeSite()
    catalog, live, _ = _environment(plugin_module, monkeypatch, tmp_path, site)
    _import(catalog, 10)
    site.published.clear()

    _sync(catalog)
    _sync(catalog)

    assert _managed_ids(plugin_module, live) == {10}
    assert plugin_module.load_signed_out_imports() == {10: "unavailable"}
    posts = [request for request in site.requests if request[0] == "POST"]
    assert len(posts) == 1  # not retried on every sync

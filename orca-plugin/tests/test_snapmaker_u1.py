"""Snapmaker U1 heads through Moonraker.

The answers follow Snapmaker/u1-klipper 7ac453b5 (print_task_config.py,
kinematics/extruder.py); they are built from that source, not captured from a
printer.
"""


def _heads(**overrides):
    config = {
        "filament_exist": [True, True, False, True],
        "filament_type": ["PLA", "PETG", "NONE", "PLA"],
        "filament_sub_type": ["SILK", "NONE", "NONE", "CF"],
        "filament_color_rgba": ["FF0000FF", "1A73E8FF", "FFFFFFFF", "NONE"],
        "filament_vendor": ["Snapmaker", "Generic", "NONE", "NONE"],
    }
    config.update(overrides)
    return {"print_task_config": config, "toolhead": {"extruder": "extruder1"}}


def _moonraker(status):
    def call(_connection, path, payload=None, timeout=None, raw_text=False):
        if path == "/printer/objects/list":
            return 200, {"result": {"objects": ["print_stats", "toolhead", "print_task_config"]}}, ""
        if path == "/printer/objects/query":
            assert set(payload["objects"]) == {"print_task_config", "toolhead"}
            return 200, {"result": {"status": status}}, ""
        raise AssertionError(path)

    return call


def test_the_four_heads_become_four_slots(plugin_module, monkeypatch):
    monkeypatch.setattr(plugin_module, "_moonraker_json", _moonraker(_heads()))

    slots = plugin_module.read_printer_material_snapshot({"print_host": "u1:7125"})["qidi_slots"]

    assert [slot["provider_index"] for slot in slots] == [0, 1, 2, 3]
    assert [slot["present"] for slot in slots] == [True, True, False, True]
    # Material names follow OrcaSlicer's own Snapmaker agent: a finish such as
    # SILK is not a material type, so the head shows PLA.
    assert (slots[0]["material"], slots[0]["color_hex"]) == ("PLA", "FF0000")
    assert (slots[1]["material"], slots[1]["color_hex"]) == ("PETG", "1A73E8")
    assert "material" not in slots[2]
    # "NONE" is the firmware's word for unknown: no colour is made up.
    assert slots[3]["material"] == "PLA-CF" and "color_hex" not in slots[3]
    assert [slot["active_feed"] for slot in slots] == [False, True, False, False]


def test_a_head_without_a_known_type_reports_presence_only(plugin_module):
    slots = plugin_module.parse_snapmaker_slots(
        _heads(filament_type=["NONE"] * 4, filament_exist=[True, "yes", False])
    )

    assert [slot["present"] for slot in slots] == [True, None, False, None]
    assert all("material" not in slot for slot in slots)


def test_an_unknown_toolhead_names_no_feeding_head(plugin_module):
    status = _heads()
    status["toolhead"] = {"extruder": "extruder7"}

    assert plugin_module.snapmaker_active_head(status) is None
    assert all("active_feed" not in slot for slot in plugin_module.parse_snapmaker_slots(status))


def test_head_changes_are_counted_over_all_four_heads(plugin_module):
    status = {name: {"switch_count": count} for name, count in zip(
        ("extruder", "extruder1", "extruder2", "extruder3"), (3, 2, 0, 1)
    )}
    assert plugin_module.snapmaker_switch_mark(status) == 6
    del status["extruder2"]
    assert plugin_module.snapmaker_switch_mark(status) is None


def test_a_loaded_head_without_a_material_has_no_colour(plugin_module):
    # A head with filament but no spool data reports the factory default
    # FFFFFFFF; that means "unknown", not a white spool. A known material
    # with the same value is a real white spool and keeps it.
    slots = plugin_module.parse_snapmaker_slots(_heads(
        filament_exist=[True, True, True, True],
        filament_type=["NONE", "PLA", "NONE", "NONE"],
        filament_sub_type=["NONE"] * 4,
        filament_color_rgba=["FFFFFFFF", "FFFFFFFF", "1B5E20FF", "NONE"],
    ))

    assert [slot["present"] for slot in slots] == [True] * 4
    assert "color_hex" not in slots[0] and "material" not in slots[0]
    assert (slots[1]["material"], slots[1]["color_hex"]) == ("PLA", "FFFFFF")
    assert slots[2]["color_hex"] == "1B5E20"
    assert "color_hex" not in slots[3]


def test_only_a_fibre_sub_type_changes_the_material_name(plugin_module):
    # OrcaSlicer PR 16300: SnapSpeed, Matte and brand names are no material types;
    # a fibre loading such as CF10 is written as -CF, and only once.
    slots = plugin_module.parse_snapmaker_slots(_heads(
        filament_exist=[True] * 4,
        filament_type=["PLA", "PA12-CF", "PETG", "PLA"],
        filament_sub_type=["SNAPSPEED", "CF10", "GF30", "MATTE"],
        filament_color_rgba=["E2DEDBFF"] * 4,
    ))
    assert [slot["material"] for slot in slots] == ["PLA", "PA12-CF", "PETG-GF", "PLA"]


def test_a_head_keeps_the_printer_s_own_material_name(plugin_module):
    # A real U1 answer (ha-snapmaker-u1 PR 705) spells the sub type "SnapSpeed".
    slots = plugin_module.parse_snapmaker_slots(_heads(
        filament_exist=[True, True, False, True],
        filament_type=["PLA", "PETG", "NONE", "PLA"],
        filament_sub_type=["SnapSpeed", "NONE", "NONE", "Matte"],
    ))
    assert [slot.get("material_name") for slot in slots] == [
        "PLA SnapSpeed", "PETG", None, "PLA Matte",
    ]
    assert [slot.get("material") for slot in slots] == ["PLA", "PETG", None, "PLA"]


def test_a_spool_of_several_colours_keeps_every_colour(plugin_module):
    # The firmware keeps the colours of a multicolour spool in
    # filament_color_multi (a real answer: paxx12 issue 541, firmware 1.2.0).
    multi = [
        {"nums": 2, "alpha": 255, "mode": 0, "colors": ["FF0000", "00FF00"]},
        {"nums": 3, "alpha": 255, "mode": 0, "colors": ["1a73e8", "FFD54F", "8E24AA"]},
        {"nums": 1, "alpha": 255, "mode": 0, "colors": ["FFFFFF"]},
        # Changed on the printer's screen, the list keeps the old colours
        # while filament_color_rgba has the new one (issue 541): not used.
        {"nums": 2, "alpha": 255, "mode": 0, "colors": ["003776", "FFFFFF"]},
    ]
    slots = plugin_module.parse_snapmaker_slots(_heads(
        filament_color_rgba=["FF0000FF", "1A73E8FF", "FFFFFFFF", "080A0DFF"],
        filament_color_multi=multi,
    ))

    assert [slot.get("color_hexes") for slot in slots] == [
        ["FF0000", "00FF00"], ["1A73E8", "FFD54F", "8E24AA"], None, None,
    ]
    assert slots[3]["color_hex"] == "080A0D"


def test_the_colour_list_is_asked_for(plugin_module):
    assert "filament_color_multi" in plugin_module.snapmaker_query()["print_task_config"]

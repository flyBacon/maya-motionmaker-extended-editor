"""ModelPanel display defaults, active-panel routing and exact restore test."""

import os
import sys

import maya.standalone

maya.standalone.initialize()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import viewport_display


class FakeCmds:
    def __init__(self):
        self.panels = {
            "modelPanelA": {
                "editor": "modelEditorA",
                "displayAppearance": "flatShaded",
                "wireframeOnShaded": False,
                "jointXray": False,
            },
            "modelPanelB": {
                "editor": "modelEditorB",
                "displayAppearance": "smoothShaded",
                "wireframeOnShaded": False,
                "jointXray": True,
            },
        }

    def modelPanel(self, panel, query=False, modelEditor=False):
        assert query and modelEditor
        return self.panels[panel]["editor"]

    def modelEditor(self, editor, query=False, edit=False, **kwargs):
        panel = next(name for name, data in self.panels.items() if data["editor"] == editor)
        data = self.panels[panel]
        if query and kwargs.get("exists"):
            return True
        if query:
            for key in ("displayAppearance", "wireframeOnShaded", "jointXray"):
                if kwargs.get(key):
                    return data[key]
        if edit:
            for key in ("displayAppearance", "wireframeOnShaded", "jointXray"):
                if key in kwargs:
                    data[key] = kwargs[key]
            return True
        return False


fake = FakeCmds()
original_cmds = viewport_display.cmds
original_find = viewport_display.viewport_focus.find_active_model_panel
active = ["modelPanelA"]
viewport_display.cmds = fake
viewport_display.viewport_focus.find_active_model_panel = lambda cached="": active[0]
try:
    controller = viewport_display.ViewportDisplayController()
    assert controller.apply_authoring()
    assert fake.panels["modelPanelA"]["displayAppearance"] == "smoothShaded"
    assert fake.panels["modelPanelA"]["wireframeOnShaded"] is True
    assert fake.panels["modelPanelA"]["jointXray"] is True

    assert controller.apply_export()
    assert fake.panels["modelPanelA"]["displayAppearance"] == "wireframe"
    assert fake.panels["modelPanelA"]["jointXray"] is True

    active[0] = "modelPanelB"
    assert controller.apply_export()
    assert fake.panels["modelPanelB"]["displayAppearance"] == "wireframe"
    controller.shutdown()
    assert fake.panels["modelPanelA"] == {
        "editor": "modelEditorA",
        "displayAppearance": "flatShaded",
        "wireframeOnShaded": False,
        "jointXray": False,
    }
    assert fake.panels["modelPanelB"] == {
        "editor": "modelEditorB",
        "displayAppearance": "smoothShaded",
        "wireframeOnShaded": False,
        "jointXray": True,
    }

    active[0] = ""
    no_panel = viewport_display.ViewportDisplayController()
    assert not no_panel.apply_authoring()
    assert not no_panel.apply_export()
    no_panel.shutdown()
finally:
    viewport_display.cmds = original_cmds
    viewport_display.viewport_focus.find_active_model_panel = original_find

print("MOTIONMAKER_EXTENDED_VIEWPORT_DISPLAY_OK")

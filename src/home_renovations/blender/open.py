"""Open an IFC model in Blender's interactive window with Bonsai:

    blender --python open.py -- model.ifc

The ceiling is hidden so the room can be seen from above; unhide it in the outliner.
Only bpy and the standard library may be used here.
"""

import sys

import bpy

PATH = sys.argv[sys.argv.index("--") + 1]


def _load():
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.bim.load_project(filepath=PATH)
        for obj in bpy.data.objects:
            if obj.name.startswith("IfcCovering/ceiling"):
                obj.hide_set(True)
        area.spaces.active.shading.type = "SOLID"
        bpy.ops.view3d.view_all()
    # Returning nothing tells Blender not to run the timer again.


bpy.app.timers.register(_load, first_interval=1.0)

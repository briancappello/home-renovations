"""Render views of an IFC model. Runs inside Blender with Bonsai:

    blender --background --python render.py -- job.json

The job file is written by `home_renovations.render`. Only bpy and the standard library
may be used here.
"""

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

# name: (base color RGB, roughness, metallic, emission strength)
MATERIALS = {
    "wall": ((0.78, 0.76, 0.72), 0.8, 0.0, 0.0),
    "ceiling": ((0.85, 0.85, 0.85), 0.9, 0.0, 0.0),
    "subfloor": ((0.62, 0.50, 0.36), 0.7, 0.0, 0.0),
    "porcelain": ((0.93, 0.93, 0.92), 0.12, 0.0, 0.0),
    "wood": ((0.45, 0.30, 0.18), 0.5, 0.0, 0.0),
    "stone": ((0.80, 0.80, 0.78), 0.25, 0.0, 0.0),
    "chrome": ((0.90, 0.90, 0.90), 0.1, 1.0, 0.0),
    "glass": ((0.80, 0.90, 0.95), 0.05, 0.0, 0.0),
    "mirror": ((0.92, 0.92, 0.92), 0.02, 1.0, 0.0),
    "light": ((1.0, 0.95, 0.85), 0.5, 0.0, 8.0),
    "framing": ((0.76, 0.62, 0.42), 0.8, 0.0, 0.0),
    "neutral": ((0.70, 0.70, 0.70), 0.6, 0.0, 0.0),
}


def main() -> None:
    job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text())
    for run in job["runs"]:
        render_run(job, run)


def render_run(job, run) -> None:
    """Load one model and render its views."""
    bpy.ops.wm.read_homefile(use_empty=True)
    bpy.ops.bim.load_project(filepath=run["ifc"])

    scene = bpy.context.scene
    setup_render(scene, job)
    setup_world(scene)
    apply_materials(run["materials"])
    for light in run.get("lights", []):
        add_area_light(scene, light)
    for surface in run.get("surfaces", []):
        add_surface(scene, surface)

    for view in run["views"]:
        hidden = set(view.get("hide", []))
        only = set(view["show_only"]) if "show_only" in view else None
        for obj in bpy.data.objects:
            if obj.type == "MESH":
                obj.hide_render = (
                    obj.name in hidden
                    or obj.name.startswith("IfcOpeningElement")
                    or (only is not None and obj.name not in only)
                )
        width, height = view.get("resolution", job["resolution"])
        scene.render.resolution_x, scene.render.resolution_y = width, height
        scene.camera = make_camera(scene, view)
        scene.render.filepath = view["output"]
        bpy.ops.render.render(write_still=True)
        print(f"RENDERED {view['output']}")


def setup_render(scene, job) -> None:
    scene.render.engine = "CYCLES"
    scene.render.image_settings.file_format = "PNG"
    scene.cycles.samples = job["samples"]
    scene.cycles.use_denoising = True
    scene.view_settings.view_transform = "AgX"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for device_type in ("OPTIX", "CUDA", "HIP", "ONEAPI"):
        try:
            prefs.compute_device_type = device_type
        except TypeError:
            continue
        prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type == device_type]
        if gpus:
            for device in prefs.devices:
                device.use = device.type == device_type
            scene.cycles.device = "GPU"
            print(f"DEVICE {device_type}")
            return
    scene.cycles.device = "CPU"
    print("DEVICE CPU")


def setup_world(scene) -> None:
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.75, 0.80, 0.88, 1.0)
    background.inputs["Strength"].default_value = 0.6
    scene.world = world


def make_material(name: str):
    color, roughness, metallic, emission = MATERIALS.get(name, MATERIALS["neutral"])
    material = bpy.data.materials.get(f"hr-{name}") or bpy.data.materials.new(f"hr-{name}")
    material.use_nodes = True
    bsdf = material.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if emission:
        bsdf.inputs["Emission Color"].default_value = (*color, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission
    if name == "glass":
        bsdf.inputs["Transmission Weight"].default_value = 0.9
    return material


def apply_materials(assignments: dict) -> None:
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        material = make_material(assignments.get(obj.name, "neutral"))
        obj.data.materials.clear()
        obj.data.materials.append(material)


# finish: (roughness, coat weight)
FINISHES = {"polished": (0.08, 0.6), "matte": (0.45, 0.0), "glass": (0.03, 1.0)}


def srgb_to_linear(channel: float) -> float:
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def surface_material(surface):
    key = surface["image"] or surface["color"] or surface["finish"]
    name = f"hr-surface-{surface['finish']}-{Path(key).name}"
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    bsdf = nodes["Principled BSDF"]
    if surface["image"]:
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(surface["image"], check_existing=True)
        texture.extension = "REPEAT"
        material.node_tree.links.new(texture.outputs["Color"], bsdf.inputs["Base Color"])
        roughness, coat = FINISHES.get(surface["finish"], (0.4, 0.0))
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Coat Weight"].default_value = coat
    else:
        hex_color = (surface["color"] or "#bbbbbb").lstrip("#")
        rgb = [srgb_to_linear(int(hex_color[i : i + 2], 16) / 255) for i in (0, 2, 4)]
        bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.9
    return material


def add_surface(scene, surface) -> None:
    """Flat tile faces with texture coordinates, built straight from the job."""
    vertices, faces = [], []
    for face in surface["faces"]:
        faces.append(list(range(len(vertices), len(vertices) + len(face))))
        vertices += [tuple(p) for p in face]
    mesh = bpy.data.meshes.new(surface["name"])
    mesh.from_pydata(vertices, [], faces)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    flat_uvs = [tuple(uv) for face in surface["uvs"] for uv in face]
    for loop in mesh.loops:
        uv_layer.data[loop.index].uv = flat_uvs[loop.vertex_index]
    mesh.update()
    obj = bpy.data.objects.new(surface["name"], mesh)
    obj.data.materials.append(surface_material(surface))
    scene.collection.objects.link(obj)


def add_area_light(scene, light) -> None:
    data = bpy.data.lights.new(light["name"], type="AREA")
    data.energy = light["watts"]
    data.size = light["size"]
    obj = bpy.data.objects.new(light["name"], data)
    obj.location = light["location"]
    # Stand-in lights only light the scene; they must not show up in mirrors.
    obj.visible_glossy = light.get("reflected", True)
    scene.collection.objects.link(obj)


def make_camera(scene, view):
    data = bpy.data.cameras.new(view["name"])
    data.lens = view["lens"]
    obj = bpy.data.objects.new(view["name"], data)
    scene.collection.objects.link(obj)
    obj.location = view["location"]
    direction = Vector(view["look_at"]) - Vector(view["location"])
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    if "ortho_scale" in view:
        data.type = "ORTHO"
        data.ortho_scale = view["ortho_scale"]
    data.clip_end = 1000
    return obj


if __name__ == "__main__":
    main()

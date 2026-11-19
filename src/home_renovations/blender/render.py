"""Render views of an IFC model. Runs inside Blender with Bonsai:

    blender --background --python render.py -- job.json

The job file is written by `home_renovations.render`. Only bpy and the standard library
may be used here.
"""

import json
import math
import re
import sys
from pathlib import Path

import bpy
from mathutils import Vector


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
    apply_materials(run["materials"], run["looks"])
    replaced = {model["object"] for model in run.get("models", [])}
    for model in run.get("models", []):
        add_model(scene, model)
    for light in run.get("lights", []):
        add_area_light(scene, light)
    for surface in run.get("surfaces", []):
        add_surface(scene, surface)

    for view in run["views"]:
        hidden = set(view.get("hide", []))
        only = set(view["show_only"]) if "show_only" in view else None
        for obj in bpy.data.objects:
            if obj.type == "MESH":
                name = obj.get("hr_name", obj.name)  # a model takes its item's name
                obj.hide_render = (
                    name in hidden
                    or name.startswith("IfcOpeningElement")
                    or (only is not None and name not in only)
                    or ("hr_name" not in obj and obj.name in replaced)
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


def make_material(key: str, look):
    """A material from the job's description of an appearance."""
    name = f"hr-{key}"
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    bsdf = nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*look["color"], 1.0)
    bsdf.inputs["Roughness"].default_value = look["roughness"]
    bsdf.inputs["Metallic"].default_value = look["metallic"]
    bsdf.inputs["Coat Weight"].default_value = look["coat"]
    # For metals, the specular tint colors the highlights at glancing angles.
    bsdf.inputs["Specular Tint"].default_value = (*look["specular_tint"], 1.0)
    if look["transmission"]:
        bsdf.inputs["Transmission Weight"].default_value = look["transmission"]
    if look["emission"]:
        bsdf.inputs["Emission Color"].default_value = (*look["color"], 1.0)
        bsdf.inputs["Emission Strength"].default_value = look["emission"]
    if look["image"]:
        image = bpy.data.images.load(look["image"], check_existing=True)
        color = project_image(material.node_tree, image, *look["image_size"])
        material.node_tree.links.new(color, bsdf.inputs["Base Color"])
    return material


def project_image(tree, image, width: float, height: float):
    """A photo repeating at its real size on every face of an item. The photo's width runs
    along the item's x (its length) on the top, front, and back, and along y on the ends;
    its height runs up, or along y on top. Returns the color output."""
    nodes, links = tree.nodes, tree.links

    def math(operation, a, b=None):
        node = nodes.new("ShaderNodeMath")
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b), strict=False):
            if value is None:
                continue
            if isinstance(value, float | int):
                socket.default_value = value
            else:
                links.new(value, socket)
        return node.outputs[0]

    coords = nodes.new("ShaderNodeTexCoord")
    position = nodes.new("ShaderNodeSeparateXYZ")
    links.new(coords.outputs["Object"], position.inputs[0])
    absolute = nodes.new("ShaderNodeVectorMath")
    absolute.operation = "ABSOLUTE"
    links.new(coords.outputs["Normal"], absolute.inputs[0])
    normal = nodes.new("ShaderNodeSeparateXYZ")
    links.new(absolute.outputs[0], normal.inputs[0])
    x, y, z = (position.outputs[i] for i in range(3))
    nx, ny, nz = (normal.outputs[i] for i in range(3))

    def face(u, v):
        combine = nodes.new("ShaderNodeCombineXYZ")
        links.new(math("DIVIDE", u, width), combine.inputs[0])
        links.new(math("DIVIDE", v, height), combine.inputs[1])
        texture = nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "REPEAT"
        links.new(combine.outputs[0], texture.inputs["Vector"])
        return texture.outputs["Color"]

    def mix(factor, a, b):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        links.new(factor, node.inputs["Factor"])
        sockets = [s for s in node.inputs if s.type == "RGBA"]
        links.new(a, sockets[0])
        links.new(b, sockets[1])
        return next(s for s in node.outputs if s.type == "RGBA")

    sides = mix(math("GREATER_THAN", ny, nx), face(y, z), face(x, z))
    return mix(math("GREATER_THAN", nz, math("MAXIMUM", nx, ny)), sides, face(x, y))


def apply_materials(assignments: dict, looks: dict) -> None:
    """Parts with their own appearance keep it: the model names their material slots
    after it. Everything else gets its object's appearance."""
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        smooth(obj.data)
        slots = [
            re.sub(r"\.\d{3}$", "", s.material.name) if s.material else ""
            for s in obj.material_slots
        ]
        if slots and all(key in looks for key in slots):
            for slot, key in zip(obj.material_slots, slots):
                slot.material = make_material(key, looks[key])
            continue
        key = assignments.get(obj.name, "look/neutral")
        obj.data.materials.clear()
        obj.data.materials.append(make_material(key, looks.get(key, looks["look/neutral"])))


def smooth(mesh) -> None:
    """Curved parts render smooth; edges sharper than 40 degrees stay crisp."""
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=math.radians(40))


def add_model(scene, model) -> None:
    """Import a 3D model and fit it to its item: scaled evenly to fit inside the item's
    size, standing on its bottom, with its back against the item's back. Models face
    forward along glTF's +Z (OBJ's +Z), which is the item's front."""
    path = model["path"]
    before = set(bpy.data.objects)
    if path.lower().endswith((".glb", ".gltf")):
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        bpy.ops.wm.obj_import(filepath=path)
    meshes = [o for o in set(bpy.data.objects) - before if o.type == "MESH"]
    for obj in meshes:
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = world
    for obj in set(bpy.data.objects) - before:
        if obj.type != "MESH":
            bpy.data.objects.remove(obj)
    if not meshes:
        print(f"MODEL EMPTY {path}")
        return
    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    low = Vector([min(c[i] for c in corners) for i in range(3)])
    high = Vector([max(c[i] for c in corners) for i in range(3)])
    extent = high - low
    width, depth, height = model["size"]
    scale = min(
        width / max(extent.x, 1e-6), depth / max(extent.y, 1e-6), height / max(extent.z, 1e-6)
    )
    # Item coordinates: x to the right, y toward the back, z up; the origin is the middle
    # of the footprint at the bottom.
    offset = Vector(((low.x + high.x) / 2, high.y, low.z))
    for vertex in obj.data.vertices:
        local = (vertex.co - offset) * scale
        local.y += depth / 2
        vertex.co = local
    x_axis = model["x_axis"]
    obj.rotation_euler = (0.0, 0.0, math.atan2(x_axis[1], x_axis[0]))
    obj.location = model["location"]
    obj["hr_name"] = model["object"]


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

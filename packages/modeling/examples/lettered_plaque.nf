from packages import modeling as m
from packages import nodes

def lettered_plaque(
        word: String["Word"] = "Rato",
        major: Float["Major Radius"] = 0.709123,
        minor: Float["Minor Radius"] = 0.348954,
        thickness: Float["Thickness"] = 0.1,
        ink_width: Float["Ink Width"] = 1.0739
        ) -> Geometry:

    profile = m.ellipse(width=major * 2, height=minor * 2, segments=96)
    base = m.extrude(profile=profile, height=thickness, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    base = m.fillet(geometry=base, radius=thickness * 0.25, selection=position().z > thickness * 0.9)
    letters = node("GeometryNodeStringToCurves", inputs={"String":word, "Size":0.4}, output="Curve Instances", typ=Geometry)
    letters = nodes.realize_instances(geometry=letters)
    flat = nodes.fill_curve(curve=letters, mode="Triangles")
    bounds = m.bounds(geometry=flat)
    flat = m.translate(geometry=flat, offset=vector(-bounds.center.x, 0, 0))
    factor = ink_width / bounds.size.x
    flat = m.scale(geometry=flat, factor=vector(factor, factor, 1))
    raised = nodes.extrude_mesh(mesh=flat, offset=vector(0, 0, thickness), individual=False).mesh
    bottom = nodes.flip_faces(mesh=flat)
    text = nodes.merge_by_distance(geometry=join([raised, bottom]), distance=0.00001)
    text = m.rotate(geometry=text, angle=1.570796327, axis=vector(1, 0, 0))
    text = m.translate(geometry=text, offset=vector(0, thickness * 0.5, thickness * 0.5))

    return m.union(a=base, b=text)

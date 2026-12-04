from packages import modeling as m
from packages import math
from packages import nodes

def notched_ring(
        radius: Float["Outer Radius"] = 4.0,
        rim: Float["Rim"] = 1.2,
        thickness: Float["Thickness"] = 1.0,
        teeth: Int["Notches"] = 20,
        notch_depth: Float["Notch Depth"] = 0.9
        ) -> Geometry:

    ring = m.translate(geometry=m.tube(outer_radius=radius, inner_radius=radius - rim, height=thickness, segments=160, __inline__=False), offset=vector(0, 0, thickness * 0.5))
    half = 3.141592654 * (2 * radius - notch_depth) / teeth * 0.3
    corner = math.sqrt(radius * radius - half * half)
    c = 0.08
    cutter_profile = m.polygon(points=[vector(radius - notch_depth, -half + c, 0), vector(radius - notch_depth + c, -half, 0), vector(corner - c, -half, 0), vector(radius + 0.3, -half - 0.3, 0), vector(radius + 0.3, half + 0.3, 0), vector(corner - c, half, 0), vector(radius - notch_depth + c, half, 0), vector(radius - notch_depth, half - c, 0)])
    cutter = m.translate(geometry=m.extrude(profile=cutter_profile, height=thickness * 0.5 + 0.2, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001), offset=vector(0, 0, -0.2))
    cutter = m.translate(geometry=cutter, offset=vector(-radius, 0, 0))
    # Place and rotate local cutters on a nonzero radius circle.
    tools = m.circular_pattern(geometry=cutter, count=teeth, radius=radius, start_angle=0.031, realize=True)
    solid = m.difference(a=ring, b=tools, solver="FLOAT")

    return nodes.merge_by_distance(geometry=solid, distance=0.00008)

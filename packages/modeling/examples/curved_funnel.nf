from packages import modeling as m
from packages import math

def curved_funnel(
        bottom_radius: Float["Outlet Radius"] = 1.9,
        top_radius: Float["Mouth Radius"] = 8.0,
        height: Float["Height"] = 12.5,
        thickness: Float["Wall Thickness"] = 0.25,
        segments: Int["Radial Segments"] = 64,
        levels: Int["Vertical Segments"] = 25
        ) -> Geometry:

    p = position()
    angle = p.x * 6.283185307179586
    radius = bottom_radius + (top_radius - bottom_radius) * p.y * p.y
    surface = m.parametric_surface(count_u=segments, count_v=levels,
        position=vector(radius * math.cos(angle), radius * math.sin(angle), height * p.y),
        closed_u=True)

    return m.solidify(geometry=surface, thickness=thickness, offset=-1.0, __inline__=False)

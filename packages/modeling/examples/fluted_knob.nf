from packages import modeling as m
from packages import math

def fluted_knob(
        radius: Float["Radius"] = 2.5,
        height: Float["Height"] = 2.2,
        flutes: Int["Flute Count"] = 12,
        flute_depth: Float["Flute Depth"] = 0.35,
        bore_radius: Float["Bore Radius"] = 0.65,
        bore_depth: Float["Bore Depth"] = 1.4,
        radial_samples: Int["Radial Samples"] = 144,
        vertical_samples: Int["Vertical Samples"] = 25
        ) -> Geometry:

    p = position()
    angle = p.x * 6.283185307179586
    taper = 1.0 - 0.15 * (2.0 * p.y - 1.0) ** 4
    groove = flute_depth * (1.0 - math.cos(angle * flutes)) * 0.5 * math.sin(p.y * 3.141592653589793)
    r = radius * taper - groove
    surface = m.parametric_surface(count_u=radial_samples, count_v=vertical_samples,
        position=vector(r * math.cos(angle), r * math.sin(angle), height * p.y),
        closed_u=True)

    body = m.cap(geometry=surface, __inline__=False)
    body = m.cap(geometry=body, origin=vector(0, 0, height), __inline__=False)

    return m.hole(geometry=body, radius=bore_radius, depth=bore_depth + 0.1,
                  origin=(0, 0, -0.1))

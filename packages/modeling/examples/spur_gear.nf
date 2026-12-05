from packages import modeling as m
from packages import math
from packages import nodes

def spur_gear(
        teeth: Int["Teeth"] = 20,
        outer_radius: Float["Outer Radius"] = 1.0,
        tooth_depth: Float["Tooth Depth"] = 0.15,
        thickness: Float["Thickness"] = 0.22,
        bore: Float["Bore Radius"] = 0.24
        ) -> Geometry:

    # Approximate radial tooth form, not an involute gear.
    profile = m.circle(radius=1.0, segments=teeth * 12)
    p = position()
    theta = math.atan2(p.y, p.x)
    wave = math.cos(theta * teeth)
    crest = math.saturate(wave * 1.2 + 0.5)
    rad = outer_radius - tooth_depth * (1.0 - crest)
    profile = nodes.set_position(geometry=profile, position=vector(p.x * rad, p.y * rad, 0))
    gear = m.extrude(profile=profile, height=thickness, __inline__=False, profile_mode="CONTOUR")

    return m.hole(geometry=gear, radius=bore, depth=thickness * 3, origin=vector(0, 0, -thickness), segments=64)

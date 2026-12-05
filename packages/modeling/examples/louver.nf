from packages import modeling as m
from packages import nodes

def louver(
        blades: Int["Blades"] = 7,
        width: Float["Width"] = 1.25,
        spacing: Float["Spacing"] = 0.16,
        blade_angle: Float["Blade Angle"] = 0.55
        ) -> Geometry:

    h = blades * spacing + 0.15
    frame = m.box(width=width + 0.14, depth=0.18, height=h)
    opening = m.rectangle(width=width, height=h - 0.13)
    frame = m.pocket(geometry=frame, profile=opening, depth=0.36, origin=(0, 0.18, 0), axis=(0, -1, 0), solver="EXACT")
    slat = m.fillet(geometry=m.box(width=width - 0.018, depth=0.13, height=0.025), radius=0.008)
    slat = m.rotate(geometry=slat, angle=blade_angle, axis=(1, 0, 0))
    slat = m.translate(geometry=slat, offset=vector(0, 0, -(blades - 1) * spacing / 2))
    slats = m.linear_pattern(geometry=slat, count=blades, offset=vector(0, 0, spacing), realize=True)

    return join([frame, slats])

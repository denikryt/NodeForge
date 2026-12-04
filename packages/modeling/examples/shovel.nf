from packages import modeling as m
from packages import math
from packages import nodes

def shovel(
        blade_width: Float["Blade Width"] = 2.5,
        blade_span: Float["Blade Length"] = 3.1,
        camber: Float["Scoop Depth"] = 0.35,
        shaft_span: Float["Shaft Length"] = 9.0,
        blade_angle: Float["Blade Angle (rad)"] = 0.15
        ) -> Geometry:

    half = blade_width * 0.5
    outline = m.polygon(points=[
        vector(-half * 0.82, 0, 0),
        vector(-half, -blade_span * 0.22, 0),
        vector(-half * 0.95, -blade_span * 0.68, 0),
        vector(-half * 0.65, -blade_span * 0.88, 0),
        vector(0, -blade_span, 0),
        vector(half * 0.65, -blade_span * 0.88, 0),
        vector(half * 0.95, -blade_span * 0.68, 0),
        vector(half, -blade_span * 0.22, 0),
        vector(half * 0.82, 0, 0)
    ])
    blade = m.extrude(profile=outline, height=0.04, profile_mode="CONTOUR", weld_distance=0.00001)
    blade = nodes.triangulate(mesh=blade)
    blade = nodes.subdivide_mesh(mesh=blade, level=3)
    p = position()
    scoop = camber * math.pow(p.x / half, 2.0) * (1.0 + p.y / blade_span * 0.65)
    blade = m.displace(geometry=blade, offset=vector(0, 0, scoop))
    blade = m.rotate(geometry=blade, angle=blade_angle, axis=(1, 0, 0))

    shaft = m.rotate(geometry=m.cylinder(radius=0.15, height=shaft_span, segments=32), angle=-1.57079632679, axis=(1, 0, 0))
    shaft = m.translate(geometry=shaft, offset=vector(0, shaft_span * 0.5 - 0.18, 0.15))
    grip = m.rotate(geometry=m.cylinder(radius=0.23, height=1.4, segments=32), angle=1.57079632679, axis=(0, 1, 0))
    grip = m.translate(geometry=grip, offset=vector(0, shaft_span - 0.18, 0.15))

    return join([blade, shaft, grip])

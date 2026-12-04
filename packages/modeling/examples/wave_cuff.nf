from packages import modeling as m
from packages import math
from packages import nodes

def wave_cuff(
        radius: Float["Inner Radius"] = 3.2,
        opening: Float["Opening Angle (rad)"] = 1.55,
        wave_height: Float["Wave Height"] = 1.6,
        waves: Int["Wave Count"] = 3,
        line_width: Float["Line Width"] = 0.35,
        thickness: Float["Radial Thickness"] = 0.25,
        samples_per_wave: Int["Samples per Wave"] = 40
        ) -> Geometry:

    angle = 6.283185307179586 - opening
    arc_length = radius * angle
    t = position().x
    x = line_width * 0.5 + t * (arc_length - line_width)
    y = wave_height * 0.5 * math.cos(t * waves * 6.283185307179586)

    path = m.parametric_curve(count=waves * samples_per_wave + 1,
        position=vector(x, y, 0), __inline__=False)
    opposite = m.mirror(geometry=path, normal=(0, 1, 0))
    pattern = m.stroke(path=join([path, opposite]), width=line_width,
        join="ROUND", cap="ROUND", __inline__=False)

    band = m.extrude(profile=pattern, height=thickness, profile_mode="REGION", __inline__=False)
    band = nodes.subdivide_mesh(mesh=band, level=1)
    band = m.bend(geometry=band, angle=angle, axis=(1, 0, 0),
        direction=(0, 0, -1), start=0.0, end=arc_length, __inline__=False)
    band = m.translate(geometry=band, offset=vector(0, 0, radius))

    return m.rotate(geometry=band, angle=1.570796326794897, axis=(1, 0, 0))

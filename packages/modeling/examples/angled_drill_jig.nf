from packages import modeling as m
from packages import math

def angled_drill_jig(
        width: Float["Plate Width"] = 6.4,
        depth: Float["Plate Depth"] = 4.8,
        thickness: Float["Plate Thickness"] = 0.45,
        tilt: Float["Tilt (rad)"] = 0.42,
        target_x: Float["Datum X"] = 1.2,
        target_y: Float["Datum Y"] = -0.7,
        bore_radius: Float["Guide Radius"] = 0.45
        ) -> Geometry:

    # A base-mounted datum is converted to coordinates of the tilted guide.
    pivot = vector(0, 0, 3.4)
    guide_frame = m.frame(origin=pivot, direction=vector(0, math.sin(tilt), math.cos(tilt)), up=(1, 0, 0), up_axis="X")
    inv = m.inverse_frame(origin=guide_frame.origin, rotation=guide_frame.rotation)
    local_pt = m.transform_point(point=vector(target_x, target_y, pivot.z), translation=inv.origin, rotation=inv.rotation)
    center = vector(local_pt.x, local_pt.y, 0)

    profile = m.rounded_rectangle(width=width, height=depth, radius=0.4, segments=8)
    bore = m.translate(geometry=m.circle(radius=bore_radius * 1.08, segments=48), offset=center)
    area = m.profile_difference(a=profile, b=bore)
    plate = m.extrude(profile=area, height=thickness, profile_mode="REGION", __inline__=False, weld_distance=0.00001)
    bushing = m.translate(geometry=m.tube(outer_radius=bore_radius * 1.4, inner_radius=bore_radius, height=0.9, segments=48),
                          offset=center + vector(0, 0, thickness + 0.38))
    guide = m.transform(geometry=join([plate, bushing]), translation=guide_frame.origin, rotation=guide_frame.rotation)

    base = m.translate(geometry=m.fillet(geometry=m.box(width=width * 1.15, depth=depth * 1.22, height=0.5), radius=0.12), offset=vector(0, 0, 0.25))
    post = m.translate(geometry=m.cylinder(radius=0.55, height=pivot.z - 0.4, segments=32), offset=vector(0, 0, (pivot.z + 0.5) * 0.5))
    posts = m.rectangular_pattern(geometry=post, columns=2, rows=1, spacing_x=width * 0.78, spacing_y=10.0, realize=True)

    return join([base, posts, guide])

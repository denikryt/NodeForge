from packages import modeling as m
from packages import math
from packages import nodes

def mecanum_roller(
        roller_length: Float["Roller Length"] = 7.5,
        end_radius: Float["End Radius"] = 1.15,
        crown: Float["Crown Height"] = 0.8,
        axle_radius: Float["Axle Radius"] = 0.4,
        groove_radius: Float["Groove Radius"] = 0.16,
        groove_count: Int["Grooves per Side"] = 5,
        groove_twist: Float["Groove Twist (rad)"] = 1.4,
        end_margin: Float["End Margin"] = 0.4,
        center_gap: Float["Center Gap"] = 0.35
        ) -> Geometry:

    p = position()
    angle = p.x * 6.283185307179586
    z = (p.y - 0.5) * roller_length
    r = end_radius + crown * (1.0 - (2.0 * p.y - 1.0) ** 2)
    surface = m.parametric_surface(count_u=96, count_v=41,
        position=vector(r * math.cos(angle), r * math.sin(angle), z), closed_u=True)
    body = m.cap(geometry=surface, origin=vector(0, 0, -roller_length * 0.5), __inline__=False)
    body = m.cap(geometry=body, origin=vector(0, 0, roller_length * 0.5), __inline__=False)

    # Intersect the barrel with a radial helical sheet, not a fixed-radius helix.
    # The sheet must span the barrel independently of the groove radius.
    inner = math.min(end_radius, end_radius + crown) * 0.5
    outer = math.max(end_radius, end_radius + crown) * 1.1
    sheet_r = inner + (outer - inner) * p.x
    sheet_angle = 3.141592653589793 / 96.0 + groove_twist * p.y
    sheet_z = center_gap * 0.5 + (roller_length * 0.5 - end_margin - center_gap * 0.5) * p.y
    sheet = m.parametric_surface(count_u=2, count_v=64,
        position=vector(sheet_r * math.cos(sheet_angle), sheet_r * math.sin(sheet_angle), sheet_z))
    path = m.intersection_curve(a=body, b=sheet, __inline__=False)
    radius = math.abs(groove_radius)
    # Reserve the ends of the original path for the hemispheres.
    trim = math.min(radius / math.max(nodes.curve_length(curve=path), 0.000001), 0.49)
    path = nodes.trim_curve(curve=path, start=trim, end=1.0 - trim)
    path = nodes.resample_curve(curve=path, count=37)

    # Construct the tube and both hemispheres in one indexed surface.
    # 37 path rings plus 8 rings at each end, including the poles.
    # At each end the same normal and tangent define the last tube ring and cap.
    ring = math.round(p.y * 52.0)
    factor = math.clamp((ring - 8.0) / 36.0, 0.0, 1.0)
    cap_angle = (math.min(ring - 8.0, 0.0) + math.max(ring - 44.0, 0.0)) * 0.19634954084936207
    sample = nodes.sample_curve(curves=path, factor=factor)
    frame = math.cross(sample.tangent, sample.normal)
    radial = sample.normal * math.cos(angle) + frame * math.sin(angle)
    cap_radius = radius * math.max(math.cos(cap_angle), 0.0)
    center = sample.position + sample.tangent * (radius * math.sin(cap_angle))
    cutter = m.parametric_surface(count_u=24, count_v=53,
        position=center + radial * cap_radius, closed_u=True)
    cutter = nodes.merge_by_distance(geometry=cutter, distance=0.000001, mode="Connected")
    cutters = m.circular_pattern(geometry=cutter, count=groove_count, radius=0.0, realize=True)
    opposite = m.mirror(geometry=cutters, normal=(0, 0, 1))

    # Unite overlapping cutters before subtraction (negative center gap).
    cutters = m.union(a=cutters, b=opposite)
    if radius > 0.0:
        grooved = m.difference(a=body, b=cutters)
    else:
        grooved = body
    body = m.hole(geometry=grooved, radius=axle_radius, depth=roller_length + 2.0,
        origin=vector(0, 0, -roller_length * 0.5 - 1.0))

    return nodes.merge_by_distance(geometry=body, distance=0.000001, mode="Connected")

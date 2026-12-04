from packages import modeling as m
from packages import nodes

def mounting_frame(
        outer: Float["Outer Size"] = 7.0,
        window: Float["Window Size"] = 5.0,
        thickness: Float["Thickness"] = 0.635,
        corner_pitch: Float["Corner Pitch"] = 6.0
        ) -> Geometry:

    plate = m.extrude(profile=m.rectangle(width=outer, height=outer), height=thickness, profile_mode="CONTOUR", weld_distance=0.0001)
    profile = m.rounded_rectangle(width=window, height=window, radius=1.0, segments=8)
    plate = m.pocket(geometry=plate, profile=profile, depth=thickness * 3, origin=vector(0, 0, -thickness))
    hole = m.cylinder(radius=0.3, height=thickness * 3, segments=47)
    side_holes = m.rectangular_pattern(geometry=hole, columns=2, rows=1, spacing_x=6.0, spacing_y=0.0)
    plate = m.difference(a=plate, b=side_holes)
    corner = m.cylinder(radius=0.25, height=thickness * 3, segments=47)
    corners = m.rectangular_pattern(geometry=corner, columns=2, rows=2, spacing_x=corner_pitch, spacing_y=corner_pitch)
    plate = m.difference(a=plate, b=corners)
    slot = m.rotate(geometry=m.cylinder(radius=0.25, height=1.44 + 0.2, segments=49), angle=1.57079632679, axis=vector(1, 0, 0))
    slot = m.translate(geometry=slot, offset=vector(0, -outer * 0.5 + 0.62, thickness))
    plate = m.difference(a=plate, b=slot)

    return nodes.merge_by_distance(geometry=plate, distance=0.0001)

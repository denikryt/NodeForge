from packages import modeling as m

def bracket(
        width: Float["Width"] = 8.0,
        depth: Float["Depth"] = 4.0,
        thickness: Float["Thickness"] = 0.6,
        hole_d: Float["Hole Diameter"] = 0.66,
        pitch: Float["Hole Spacing"] = 5.0
        ) -> Geometry:

    profile = m.rounded_rectangle(width=width, height=depth, radius=0.4, segments=8)
    plate = m.extrude(profile=profile, height=thickness, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)
    plate = m.fillet(geometry=plate, radius=0.1, selection=position().z > thickness * 0.9)
    plate = m.hole(geometry=plate, radius=hole_d * 0.5, depth=thickness * 3, origin=vector(-pitch * 0.5, 0, -thickness))

    return m.hole(geometry=plate, radius=hole_d * 0.5, depth=thickness * 3, origin=vector(pitch * 0.5, 0, -thickness))

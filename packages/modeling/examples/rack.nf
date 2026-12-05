from packages import modeling as m

def rack(
        count: Int["Peg Count"] = 4,
        pitch: Float["Pitch"] = 3.0,
        depth: Float["Depth"] = 4.0,
        thickness: Float["Plate Thickness"] = 0.5
        ) -> Geometry:

    width = count * pitch
    profile = m.rounded_rectangle(width=width, height=depth, radius=0.3, segments=6)
    base = m.extrude(profile=profile, height=thickness, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)
    peg = m.cylinder(radius=0.3, height=2.05, segments=32)
    peg = m.chamfer(geometry=peg, distance=0.06, selection=position().z > 0.9)
    peg = m.attach(geometry=peg, target=base, offset=vector(0, 0, -0.05))
    pegs = m.rectangular_pattern(geometry=peg, columns=count, rows=1, spacing_x=pitch, spacing_y=0.0)
    hook = m.box(width=0.4, depth=1.2, height=1.25)
    hook = m.translate(geometry=hook, offset=vector(width * 0.5 - 0.4, 0, thickness + 0.575))
    base = m.union(a=base, b=join([pegs, hook, m.mirror(geometry=hook)]))
    cutter = m.cylinder(radius=0.2, height=thickness * 3, segments=32)
    cutters = m.rectangular_pattern(geometry=cutter, columns=2, rows=1, spacing_x=(count - 1) * pitch, spacing_y=0.0)
    cutters = m.translate(geometry=cutters, offset=vector(0, depth * 0.5 - 0.6, 0))

    return m.difference(a=base, b=cutters)

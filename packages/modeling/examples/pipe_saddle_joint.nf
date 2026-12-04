from packages import modeling as m
from packages import nodes

def pipe_saddle_joint(
        main_radius: Float["Main Pipe Radius"] = 2.0,
        main_length: Float["Main Pipe Length"] = 10.0,
        branch_radius: Float["Branch Pipe Radius"] = 1.2,
        branch_length: Float["Branch Pipe Length"] = 4.0,
        wall: Float["Wall Thickness"] = 0.25,
        tilt: Float["Branch Tilt (rad)"] = 0.2,
        weld_radius: Float["Weld Bead Radius"] = 0.14,
        show_weld: Bool["Show Weld"] = True
        ) -> Geometry:

    main_outer = m.rotate(geometry=m.cylinder(radius=main_radius, height=main_length, segments=64),
        angle=1.570796326794897, axis=(0, 1, 0))
    branch_outer = m.cylinder(radius=branch_radius, height=branch_length, segments=48)
    branch_outer = m.translate(geometry=branch_outer, offset=vector(0, 0, branch_length * 0.5))
    branch_outer = m.rotate(geometry=branch_outer, angle=tilt, axis=(0, 1, 0))

    seam = m.intersection_curve(a=main_outer, b=branch_outer, __inline__=False)
    seam = nodes.resample_curve(curve=seam, count=96)
    bead = m.sweep(profile=m.circle(radius=weld_radius, segments=12), path=seam,
        profile_mode="CONTOUR", __inline__=False)

    main_bore = m.rotate(geometry=m.cylinder(radius=main_radius - wall, height=main_length + wall * 2, segments=64),
        angle=1.570796326794897, axis=(0, 1, 0))
    branch_bore = m.cylinder(radius=branch_radius - wall, height=branch_length + wall * 2, segments=48)
    branch_bore = m.translate(geometry=branch_bore, offset=vector(0, 0, branch_length * 0.5))
    branch_bore = m.rotate(geometry=branch_bore, angle=tilt, axis=(0, 1, 0))

    body = m.union(a=main_outer, b=branch_outer)
    if show_weld:
        result = m.union(a=body, b=bead)
    else:
        result = body

    result = m.difference(a=result, b=m.union(a=main_bore, b=branch_bore))

    return nodes.merge_by_distance(geometry=result, distance=0.000001, mode="Connected")

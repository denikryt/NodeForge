from packages import modeling as m
from packages import nodes

def weight_stack(
        plate_count: Int["Plate Count"] = 14,
        pitch: Float["Plate Pitch"] = 0.24,
        selected: Int["Selected Plate"] = 9,
        guide_spacing: Float["Guide Spacing"] = 3.0
        ) -> Geometry:

    plate = m.box(width=4.2, depth=1.0, height=0.22)
    plate = m.fillet(geometry=plate, radius=0.02)
    plate = m.hole(geometry=plate, radius=0.08, depth=1.2, origin=(0, 0.6, 0), axis=(0, -1, 0), segments=32)
    plate = m.translate(geometry=plate, offset=vector(0, 0, 0.11))
    plates = m.linear_pattern(geometry=plate, count=plate_count, offset=vector(0, 0, pitch), realize=True)
    top = (plate_count - 1) * pitch + 0.22
    rod_profile = m.polygon(points=[vector(0, 0, 0), vector(0.175, 0, 0), vector(0.175, 0.2, 0), vector(0.125, 0.2, 0), vector(0.125, 9.0, 0), vector(0, 9.0, 0)])
    rod = m.revolve(profile=rod_profile, segments=32, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    rods = m.rectangular_pattern(geometry=rod, columns=2, rows=1, spacing_x=guide_spacing, spacing_y=0.0, realize=True)
    rods = m.translate(geometry=rods, offset=vector(0, 0, top + 0.08))
    bumper_profile = m.polygon(points=[vector(0, 0, 0), vector(0.25, 0, 0), vector(0.23, 0.6, 0), vector(0.21, 0.6, 0), vector(0.23, 0.02, 0), vector(0, 0.02, 0)])
    bumper = m.revolve(profile=bumper_profile, segments=32, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    bumpers = m.rectangular_pattern(geometry=bumper, columns=2, rows=1, spacing_x=guide_spacing, spacing_y=0.0, realize=True)
    bumpers = m.translate(geometry=bumpers, offset=vector(0, 0, -0.5))
    nut = m.difference(a=m.cylinder(radius=0.16, height=0.06, segments=6), b=m.cylinder(radius=0.0825, height=0.2, segments=32))
    nut = m.translate(geometry=nut, offset=vector(0, 0, top + 0.03))
    nuts = m.linear_pattern(geometry=nut, count=2, offset=vector(0, 0, 0.1), realize=True)
    stem = m.tube(outer_radius=0.075, inner_radius=0.06, height=0.3)
    stem = m.translate(geometry=stem, offset=vector(0, 0, top + 0.15))
    pin = m.rotate(geometry=m.cylinder(radius=0.18, height=0.03), angle=1.57079632679, axis=vector(1, 0, 0))
    pin_z = selected * pitch + 0.11
    pin = m.translate(geometry=pin, offset=vector(0, -0.62, pin_z))
    upper = top + 0.1
    spring_h = upper - pin_z
    path = nodes.spiral(resolution=20, rotations=spring_h / 0.026, start_radius=0.02, end_radius=0.02, height=spring_h)
    spring = m.sweep(profile=m.circle(radius=0.011, segments=12), path=path, profile_mode="CONTOUR")
    spring = m.translate(geometry=spring, offset=vector(0, -0.62, pin_z))
    loop_profile = m.translate(geometry=m.circle(radius=0.011, segments=12), offset=vector(0.22, 0, 0))
    loop = m.translate(geometry=m.revolve(profile=loop_profile, segments=64, profile_mode="CONTOUR", weld_distance=0.00001), offset=vector(0, 0, upper))
    neck = m.rotate(geometry=m.cylinder(radius=0.011, height=0.4, segments=12), angle=1.57079632679, axis=vector(1, 0, 0))
    neck = m.translate(geometry=neck, offset=vector(0, -0.42, upper))

    return join([plates, rods, bumpers, nuts, stem, pin, spring, loop, neck])

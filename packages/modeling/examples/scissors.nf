from packages import modeling as m

def scissors(
        blade_span: Float["Blade Length"] = 12.5,
        grip_span: Float["Grip Length"] = 7.5,
        grip_width: Float["Grip Width"] = 4.3,
        thickness: Float["Arm Thickness"] = 0.45,
        opening: Float["Opening Angle (rad)"] = 0.7
        ) -> Geometry:

    r = grip_width * 0.5
    outline = m.polygon(points=[
        vector(-grip_span, -r * 0.65, 0),
        vector(-grip_span * 0.85, -r, 0),
        vector(-grip_span * 0.42, -r, 0),
        vector(-grip_span * 0.20, -r * 0.42, 0),
        vector(blade_span * 0.72, -r * 0.17, 0),
        vector(blade_span, 0, 0),
        vector(blade_span * 0.61, r * 0.30, 0),
        vector(0, r * 0.48, 0),
        vector(-grip_span * 0.28, r * 0.65, 0),
        vector(-grip_span * 0.52, r, 0),
        vector(-grip_span * 0.85, r, 0),
        vector(-grip_span, r * 0.65, 0)
    ])
    grip_hole = m.translate(geometry=m.ellipse(width=grip_span * 0.40, height=grip_width * 0.62, segments=40), offset=vector(-grip_span * 0.65, 0, 0))
    pin_hole = m.circle(radius=thickness * 0.72, segments=32)
    arm = m.extrude(profile=join([outline, grip_hole, pin_hole]), height=thickness, __inline__=False, profile_mode="REGION", weld_distance=0.0001)
    upper = m.translate(geometry=arm, offset=vector(0, 0, 0.02))
    lower = m.translate(geometry=m.mirror(geometry=arm, normal=(0, 1, 0)), offset=vector(0, 0, -thickness - 0.02))
    upper = m.rotate(geometry=upper, angle=opening * 0.5)
    lower = m.rotate(geometry=lower, angle=-opening * 0.5)
    pin = m.cylinder(radius=thickness * 0.65, height=thickness * 2.2, segments=32)
    head = m.translate(geometry=m.cylinder(radius=thickness * 0.95, height=thickness * 0.24, segments=32), offset=vector(0, 0, thickness * 1.12))
    pin = join([pin, head, m.mirror(geometry=head, normal=(0, 0, 1))])

    return join([upper, lower, pin])

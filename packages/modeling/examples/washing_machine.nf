from packages import modeling as m

def washing_machine(
        width: Float["Width"] = 0.6,
        depth: Float["Depth"] = 0.6,
        height: Float["Height"] = 0.85,
        door_angle: Float["Door Angle (rad)"] = 1.60570291,
        drawer_slide: Float["Drawer Slide"] = 0.12,
        drum_angle: Float["Drum Rotation (rad)"] = 0.0,
        dial_angle: Float["Dial Rotation (rad)"] = 0.523598776
        ) -> Geometry:

    front = width * 0.5
    center_z = 0.4
    body = m.box(width=width, depth=depth, height=height)
    body = m.fillet(geometry=body, radius=0.012, selection=True)
    body = m.translate(geometry=body, offset=vector(0, 0, height * 0.5))
    body = m.hole(geometry=body, radius=0.22, depth=depth - 0.08, origin=vector(front - depth + 0.10, 0, center_z), axis=(1, 0, 0))
    drum_profile = m.polygon(points=[
        vector(0, 0, 0), vector(0.21, 0, 0), vector(0.21, 0.38, 0),
        vector(0.20, 0.38, 0), vector(0.20, 0.01, 0), vector(0, 0.01, 0)
    ])
    drum = m.revolve(profile=drum_profile, segments=64, __inline__=False, profile_mode="CONTOUR")
    paddle = m.box(width=0.015, depth=0.025, height=0.30)
    paddle = m.translate(geometry=paddle, offset=vector(0, 0, 0.19))
    paddles = m.circular_pattern(geometry=paddle, count=3, radius=0.19, start_angle=drum_angle, realize=True)
    drum = m.rotate(geometry=join([drum, paddles]), angle=1.57079632679, axis=vector(0, 1, 0))
    drum = m.translate(geometry=drum, offset=vector(front - 0.40, 0, center_z))
    ring_profile = m.polygon(points=[vector(0.15, 0, 0), vector(0.24, 0, 0), vector(0.24, 0.045, 0), vector(0.1605, 0.045, 0), vector(0.1605, 0.014, 0), vector(0.15, 0.014, 0)])
    ring = m.revolve(profile=ring_profile, __inline__=False, profile_mode="CONTOUR")
    glass = m.translate(geometry=m.cylinder(radius=0.16, height=0.016), offset=vector(0, 0, 0.022))
    door = m.rotate(geometry=join([ring, glass]), angle=1.57079632679, axis=vector(0, 1, 0))
    door = m.translate(geometry=door, offset=vector(front + 0.001, 0, center_z))
    handle = m.box(width=0.03, depth=0.024, height=0.11)
    handle = m.translate(geometry=handle, offset=vector(front + 0.06, 0.20, center_z))
    # Hinge at the cabinet-facing edge of the door, on the vertical axis.
    door = m.rotate(geometry=join([door, handle]), angle=-door_angle, axis=(0, 0, 1), pivot=vector(front + 0.001, -0.24, center_z))
    drawer_cut = m.box(width=0.24, depth=0.20, height=0.10)
    drawer_cut = m.translate(geometry=drawer_cut, offset=vector(front - 0.11, 0.15, height - 0.075))
    body = m.difference(a=body, b=drawer_cut)
    drawer = m.box(width=0.231, depth=0.19, height=0.09)
    drawer = m.translate(geometry=drawer, offset=vector(front - 0.115 + drawer_slide, 0.15, height - 0.075))
    face = m.box(width=0.015, depth=0.22, height=0.12)
    face = m.translate(geometry=face, offset=vector(front + 0.0075 + drawer_slide, 0.15, height - 0.075))
    dial = m.rotate(geometry=m.cylinder(radius=0.03, height=0.03), angle=1.57079632679, axis=vector(0, 1, 0))
    marker = m.box(width=0.003, depth=0.006, height=0.012)
    marker = m.translate(geometry=marker, offset=vector(0.016, 0, 0.019))
    dial = m.rotate(geometry=join([dial, marker]), angle=dial_angle, axis=vector(1, 0, 0))
    dial = m.translate(geometry=dial, offset=vector(front + 0.015, -0.15, height - 0.075))

    return join([body, drum, door, drawer, face, dial])

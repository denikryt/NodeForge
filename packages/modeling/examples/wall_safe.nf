from packages import modeling as m

def wall_safe(
        width: Float["Case Width"] = 4.8,
        depth: Float["Case Depth"] = 3.6,
        height: Float["Case Height"] = 5.7,
        wall: Float["Wall Thickness"] = 0.26,
        door_angle: Float["Door Angle (rad)"] = 0.7,
        dial_angle: Float["Dial Angle (rad)"] = 0.4
        ) -> Geometry:

    case = m.fillet(geometry=m.box(width=width, depth=depth, height=height), radius=wall * 0.22)
    cavity = m.box(width=width - 2 * wall, depth=depth, height=height - 2 * wall)
    cavity = m.translate(geometry=cavity, offset=vector(0, -wall, 0))
    case = m.difference(a=case, b=cavity)

    door = m.fillet(geometry=m.box(width=width - wall * 2.18, depth=wall * 1.6, height=height - wall * 2.18), radius=wall * 0.2)
    door = m.translate(geometry=door, offset=vector(0, -depth * 0.5 + wall * 0.5, 0))
    dial = m.tube(outer_radius=width * 0.09, inner_radius=width * 0.025, height=wall * 0.9, segments=64)
    marker = m.translate(geometry=m.box(width=width * 0.012, depth=width * 0.025, height=wall * 0.55), offset=vector(0, width * 0.065, wall * 0.5))
    dial = m.rotate(geometry=join([dial, marker]), angle=dial_angle)
    dial = m.rotate(geometry=dial, angle=1.57079632679, axis=(1, 0, 0))
    dial = m.translate(geometry=dial, offset=vector(width * 0.18, -depth * 0.5 - wall * 0.7, height * 0.15))
    lever = m.rotate(geometry=m.cylinder(radius=wall * 0.3, height=width * 0.18, segments=24), angle=1.57079632679, axis=(0, 1, 0))
    lever = m.translate(geometry=lever, offset=vector(width * 0.18, -depth * 0.5 - wall * 0.53, -height * 0.15))
    door = m.rotate(geometry=join([door, dial, lever]), angle=-door_angle, pivot=vector(-width * 0.5 + wall * 1.09, -depth * 0.5 - wall * 0.3, 0))

    return join([case, door])

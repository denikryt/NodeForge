from packages import modeling as m

def chair(
        width: Float["Width"] = 0.44,
        depth: Float["Depth"] = 0.42,
        seat_h: Float["Seat Height"] = 0.45,
        back_h: Float["Back Height"] = 0.42
        ) -> Geometry:

    t = 0.03
    inset = 0.035
    leg_h = seat_h - t
    leg = m.cone(radius=0.013, height=leg_h, top_radius=0.018, segments=32)
    leg = m.translate(geometry=leg, offset=vector(0, 0, leg_h * 0.5))
    legs = m.rectangular_pattern(geometry=leg, columns=2, rows=2, spacing_x=width - 2 * inset, spacing_y=depth - 2 * inset, realize=True)
    seat = m.box(width=width, depth=depth, height=t)
    seat = m.fillet(geometry=seat, radius=0.008, selection=position().z > 0.01)
    seat = m.attach(geometry=seat, target=legs)
    back = m.box(width=width - 0.04, depth=0.024, height=back_h)
    back = m.fillet(geometry=back, radius=0.006, selection=position().z > back_h * 0.45)
    back = m.attach(geometry=back, target=seat, offset=vector(0, depth * 0.5 - 0.02, 0))
    button = m.revolve(profile=m.polygon(points=[
        vector(0, 0, 0), vector(0.008, 0, 0), vector(0.0074, 0.0025, 0),
        vector(0.005, 0.0042, 0), vector(0, 0.005, 0)
    ]), segments=32, __inline__=False, profile_mode="CONTOUR")
    buttons = m.rectangular_pattern(geometry=button, columns=3, rows=2, spacing_x=0.1, spacing_y=0.11, realize=True)
    buttons = m.rotate(geometry=buttons, angle=1.57079632679, axis=vector(1, 0, 0))
    buttons = m.translate(geometry=buttons, offset=vector(0, depth * 0.5 - 0.032, seat_h + back_h * 0.6))
    rail = m.rotate(geometry=m.cylinder(radius=0.009, height=depth - 2 * inset), angle=1.57079632679, axis=vector(1, 0, 0))
    rail = m.translate(geometry=rail, offset=vector(0, 0, 0.16))
    rails = m.rectangular_pattern(geometry=rail, columns=2, rows=1, spacing_x=width - 2 * inset, spacing_y=0.0, realize=True)

    return join([seat, legs, back, buttons, rails])

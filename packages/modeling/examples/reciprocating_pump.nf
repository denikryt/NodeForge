from packages import modeling as m

def reciprocating_pump(
        radius: Float["Cylinder Radius"] = 1.1,
        body_height: Float["Body Height"] = 3.6,
        wall: Float["Wall Thickness"] = 0.13,
        stroke: Float["Piston Travel"] = 0.6,
        rod_radius: Float["Rod Radius"] = 0.19
        ) -> Geometry:

    body = m.tube(outer_radius=radius, inner_radius=radius - wall, height=body_height, segments=63)
    body = m.translate(geometry=body, offset=vector(0, 0, body_height * 0.5))
    base = m.translate(geometry=m.cylinder(radius=radius * 1.32, height=wall * 2.0, segments=64), offset=vector(0, 0, -wall * 0.5))
    top = m.translate(geometry=m.tube(outer_radius=radius * 1.18, inner_radius=rod_radius * 1.13, height=wall * 2.0, segments=64), offset=vector(0, 0, body_height + wall * 0.5))

    nozzle = m.rotate(geometry=m.cylinder(radius=radius * 0.29, height=radius * 0.92, segments=47), angle=1.57079632679, axis=(0, 1, 0))
    nozzle = m.translate(geometry=nozzle, offset=vector(radius * 1.26, 0, body_height * 0.25))
    housing = m.union(a=body, b=nozzle)
    housing = m.hole(geometry=housing, radius=radius * 0.20, depth=radius * 1.15, origin=vector(radius * 0.68, 0, body_height * 0.25), axis=(1, 0, 0), segments=45)

    piston_z = body_height * 0.32 + stroke
    piston = m.translate(geometry=m.cylinder(radius=radius - wall * 1.15, height=wall * 1.5, segments=64), offset=vector(0, 0, piston_z))
    rod = m.translate(geometry=m.cylinder(radius=rod_radius, height=body_height * 0.88, segments=32), offset=vector(0, 0, piston_z + body_height * 0.44))
    handle = m.rotate(geometry=m.cylinder(radius=rod_radius * 1.2, height=radius * 2.35, segments=32), angle=1.57079632679, axis=(0, 1, 0))
    handle = m.translate(geometry=handle, offset=vector(0, 0, piston_z + body_height * 0.88))

    return join([housing, base, top, piston, rod, handle])

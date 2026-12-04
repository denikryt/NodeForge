from packages import modeling as m

# Based on Ed Nisley: Shower Soap Dish.scad (2026-01-13).
def shower_soap_dish(
        width: Float["Width"] = 90.0,
        depth: Float["Depth"] = 50.0,
        height: Float["Height"] = 30.0,
        taper: Float["Base Inset"] = 10.0,
        corner: Float["Corner Radius"] = 15.0,
        wall: Float["Wall Thickness"] = 0.6,
        base_thickness: Float["Base Thickness"] = 2.0,
        drain_width: Float["Drain Width"] = 10.0,
        drain_height: Float["Drain Height"] = 3.0
        ) -> Geometry:

    lower = m.rounded_rectangle(width=width - taper, height=depth - taper, radius=corner, segments=12)
    upper = m.rounded_rectangle(width=width, height=depth, radius=corner, segments=12)
    upper = m.translate(geometry=upper, offset=vector(0, 0, height))
    outer = m.loft(sections=[lower, upper], profile_mode="CONTOUR", weld_distance=0.001)

    # The source uses a thicker floor than the side walls.
    floor_inset = taper * (1 - base_thickness / height)
    inner_bottom = m.rounded_rectangle(width=width - floor_inset - 2 * wall,
                                      height=depth - floor_inset - 2 * wall,
                                      radius=corner - wall, segments=12)
    inner_bottom = m.translate(geometry=inner_bottom, offset=vector(0, 0, base_thickness))
    inner_top = m.rounded_rectangle(width=width + 1.0 * taper / height - 2 * wall,
                                   height=depth + 1.0 * taper / height - 2 * wall,
                                   radius=corner - wall, segments=12)
    inner_top = m.translate(geometry=inner_top, offset=vector(0, 0, height + 1.0))
    cavity = m.loft(sections=[inner_bottom, inner_top], profile_mode="CONTOUR", weld_distance=0.001)
    body = m.difference(a=outer, b=cavity)
    drain = m.rounded_rectangle(width=drain_width, height=drain_height, radius=1.0, segments=8)
    drain = m.extrude(profile=drain, height=depth * 0.5, profile_mode="CONTOUR", weld_distance=0.001)
    drain = m.rotate(geometry=drain, angle=1.5707963267948966, axis=vector(1, 0, 0))
    drain = m.translate(geometry=drain, offset=vector(0, depth * 0.75, base_thickness + drain_height * 0.5 - 0.05))
    drains = m.rectangular_pattern(geometry=drain, columns=2, rows=1, spacing_x=width / 3, spacing_y=1000.0, realize=True)

    return m.difference(a=body, b=drains)

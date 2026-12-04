from packages import modeling as m

def curved_mounting_support(
        width: Float["Width"] = 4.0,
        depth: Float["Depth"] = 3.0,
        stand_height: Float["Height"] = 2.0,
        curvature: Float["Curvature"] = 0.6,
        plate_thickness: Float["Plate Thickness"] = 0.15,
        support_radius: Float["Support Radius"] = 0.35,
        show_plate: Bool["Show Plate"] = True
        ) -> Geometry:

    p = position()
    x = p.x * 2.0 - 1.0
    y = p.y * 2.0 - 1.0
    underside = m.parametric_surface(count_u=33, count_v=25,
        position=vector(x * width * 0.5, y * depth * 0.5,
            stand_height + curvature * (x * x - y * y)))
    footprint = m.rounded_rectangle(width=width, height=depth, radius=0.15, segments=8)
    base = m.extrude(profile=footprint, height=-plate_thickness)
    profile = m.circle(radius=support_radius, segments=16)
    profiles = m.rectangular_pattern(geometry=profile, columns=2, rows=2,
        spacing_x=width * 0.55, spacing_y=depth * 0.55, realize=True)

    # Choose RAYCAST instead to approximate the first hit at sampled vertices.
    posts = m.extrude_until(profile=profiles, target=underside,
        method="BOOLEAN", __inline__=False)

    if show_plate:
        plate = m.solidify(geometry=underside, thickness=plate_thickness, offset=1.0)
        result = join([base, posts, plate])
    else:
        result = join([base, posts])

    return result

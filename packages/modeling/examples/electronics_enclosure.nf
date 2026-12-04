from packages import modeling as m

# Based on CadQuery: A Parametric Enclosure.
def electronics_enclosure(
        width: Float["Width"] = 10.0,
        depth: Float["Depth"] = 15.0,
        height: Float["Height"] = 5.0,
        wall: Float["Wall Thickness"] = 0.3,
        corner: Float["Corner Radius"] = 1.0,
        inset: Float["Screw Post Inset"] = 1.2,
        post_d: Float["Screw Post Diameter"] = 1.0,
        screw_d: Float["Screw Diameter"] = 0.4,
        lip: Float["Lip Height"] = 0.1,
        gap: Float["Display Gap"] = 1.4
        ) -> Geometry:

    outline = m.rounded_rectangle(width=width, height=depth, radius=corner, segments=12)
    blank = m.extrude(profile=outline, height=height, profile_mode="CONTOUR", weld_distance=0.0001)
    case = m.shell(geometry=blank, thickness=wall, __inline__=False)
    parts = m.split(geometry=case, origin=vector(0, 0, height - wall - lip), solver="MANIFOLD",
                    __inline__=False)
    base = parts.negative
    lid = parts.positive

    # Four hollow screw bosses, fused to the floor.
    post_h = height - 2 * wall - lip + wall * 0.5
    post = m.tube(outer_radius=post_d * 0.5, inner_radius=screw_d * 0.5, height=post_h, segments=48)
    post = m.translate(geometry=post, offset=vector(0, 0, wall * 0.5 + post_h * 0.5))
    posts = m.rectangular_pattern(geometry=post, columns=2, rows=2, spacing_x=width - 2 * inset,
                                  spacing_y=depth - 2 * inset, realize=True)
    base = m.union(a=base, b=posts, solver="MANIFOLD")

    # The lid locates inside the body; its short skirt is inset by the wall.
    lip_outer = m.rounded_rectangle(width=width - 2 * wall - 0.04,
                                     height=depth - 2 * wall - 0.04,
                                     radius=corner - wall - 0.02, segments=12)
    lip_inner = m.rounded_rectangle(width=width - 4 * wall,
                                     height=depth - 4 * wall,
                                     radius=corner - 2 * wall, segments=12)
    lip_region = m.profile_difference(a=lip_outer, b=lip_inner)
    skirt = m.extrude(profile=lip_region, height=lip + wall * 0.5, profile_mode="REGION", weld_distance=0.0001)
    skirt = m.translate(geometry=skirt, offset=vector(0, 0, height - wall - lip))
    # Remove the original skirt, then add the inset locating lip.
    lid = m.split(geometry=lid, origin=vector(0, 0, height - wall + 0.01),
                  __inline__=False).positive
    skirt = m.translate(geometry=skirt, offset=vector(0, 0, -0.01))
    lid = m.union(a=lid, b=skirt)

    shank = m.cylinder(radius=screw_d * 0.5, height=wall * 4, segments=48)
    shank = m.translate(geometry=shank, offset=vector(0, 0, height - wall * 0.5))
    holes = m.rectangular_pattern(geometry=shank, columns=2, rows=2, spacing_x=width - 2 * inset,
                                  spacing_y=depth - 2 * inset, realize=True)
    lid = m.difference(a=lid, b=holes)
    recess = m.cylinder(radius=screw_d, height=0.2, segments=48)
    recess = m.translate(geometry=recess, offset=vector(0, 0, height))
    recesses = m.rectangular_pattern(geometry=recess, columns=2, rows=2, spacing_x=width - 2 * inset,
                                     spacing_y=depth - 2 * inset, realize=True)
    lid = m.difference(a=lid, b=recesses)

    lid = m.rotate(geometry=lid, angle=3.141592653589793, axis=vector(1, 0, 0),
                   pivot=vector(0, 0, height * 0.5))
    return join([base, m.translate(geometry=lid, offset=vector(width + gap, 0, 0))])

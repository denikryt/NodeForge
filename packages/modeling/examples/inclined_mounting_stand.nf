from packages import modeling as m

def inclined_mounting_stand(
        width: Float["Width"] = 4.0,
        depth: Float["Depth"] = 3.0,
        stand_height: Float["Height"] = 2.0,
        tilt: Float["Tilt (rad)"] = 0.35,
        plate_thickness: Float["Plate Thickness"] = 0.2,
        post_radius: Float["Post Radius"] = 0.23
        ) -> Geometry:

    footprint = m.rounded_rectangle(width=width, height=depth, radius=0.2, segments=8)
    base = m.extrude(profile=footprint, height=-plate_thickness, profile_mode="REGION")

    # The underside of the tilted mounting plate is the termination surface.
    underside = m.fill_profile(profile=footprint)
    underside = m.rotate(geometry=underside, angle=tilt, axis=(1, 0, 0))
    underside = m.translate(geometry=underside, offset=vector(0, 0, stand_height))
    plate = m.solidify(geometry=underside, thickness=plate_thickness, offset=1.0)

    circle = m.circle(radius=post_radius, segments=32)
    posts = m.rectangular_pattern(geometry=circle, columns=2, rows=2,
        spacing_x=width * 0.62, spacing_y=depth * 0.58, realize=True)
    posts = m.extrude_until(profile=posts, target=underside, __inline__=False)

    return join([base, posts, plate])

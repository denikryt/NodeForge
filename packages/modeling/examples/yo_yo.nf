from packages import modeling as m

def yo_yo(
        radius: Float["Outer Radius"] = 5.5,
        gap: Float["String Gap"] = 0.9,
        half_width: Float["Half Body Width"] = 2.2,
        axle_radius: Float["Axle Radius"] = 0.8,
        segments: Int["Radial Segments"] = 96
        ) -> Geometry:

    z = gap * 0.5
    profile = m.polygon(points=[
        vector(0, -z - half_width * 0.82, 0),
        vector(radius * 0.42, -z - half_width * 0.84, 0),
        vector(radius * 0.85, -z - half_width, 0),
        vector(radius * 0.98, -z - half_width * 0.9, 0),
        vector(radius, -z - half_width * 0.65, 0),
        vector(radius * 0.82, -z - half_width * 0.26, 0),
        vector(radius * 0.46, -z, 0),
        vector(axle_radius, -z, 0),
        vector(axle_radius, z, 0),
        vector(radius * 0.46, z, 0),
        vector(radius * 0.82, z + half_width * 0.26, 0),
        vector(radius, z + half_width * 0.65, 0),
        vector(radius * 0.98, z + half_width * 0.9, 0),
        vector(radius * 0.85, z + half_width, 0),
        vector(radius * 0.42, z + half_width * 0.84, 0),
        vector(0, z + half_width * 0.82, 0)
    ])

    return m.revolve(profile=profile, segments=segments, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)

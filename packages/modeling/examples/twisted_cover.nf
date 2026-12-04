from packages import modeling as m

def twisted_cover(
        depth: Float["Depth"] = 1.0,
        height: Float["Height"] = 2.4,
        start_w: Float["Start Width"] = 0.6,
        end_w: Float["End Width"] = 0.3,
        twist_angle: Float["Twist Angle (rad)"] = 3.141592653,
        segments: Int["Vertical Segments"] = 64
        ) -> Geometry:

    profile = m.rectangle(width=start_w, height=depth)
    cover = m.extrude(profile=profile, height=height, segments=segments, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)

    # Vary only the local X width; depth is unchanged.
    p = position()
    t = p.z / height
    factor = 1.0 + (end_w / start_w - 1.0) * t
    cover = m.displace(geometry=cover, offset=vector(p.x * (factor - 1.0), 0, 0))

    return m.twist(geometry=cover, angle=twist_angle, start=0.0, end=height)

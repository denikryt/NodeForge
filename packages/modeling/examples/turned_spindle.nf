from packages import modeling as m

def turned_spindle(
        base_r: Float["Base Radius"] = 5.519564,
        base_z: Float["Base Bottom"] = -1.160857,
        step_r: Float["Shoulder Radius"] = 4.487869,
        shoulder_z: Float["Shoulder Height"] = 1.0057,
        bore_r: Float["Bore Radius"] = 0.361093,
        sleeve_r: Float["Sleeve Radius"] = 0.98011,
        sleeve_top: Float["Sleeve Top"] = 5.545154,
        segments: Int["Segments"] = 80
        ) -> Geometry:

    profile = m.polygon(points=[
        vector(0, base_z, 0), vector(base_r, base_z, 0),
        vector(base_r, 0, 0), vector(step_r, 0, 0),
        vector(step_r, shoulder_z, 0), vector(sleeve_r, shoulder_z, 0),
        vector(sleeve_r, sleeve_top, 0), vector(bore_r, sleeve_top, 0),
        vector(bore_r, shoulder_z, 0), vector(0, shoulder_z, 0)
    ])

    return m.revolve(profile=profile, segments=segments, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)

from packages import modeling as m

def flanged_sleeve(
        radial_scale: Float["Radial Scale"] = 1.0,
        axial_scale: Float["Axial Scale"] = 1.0,
        segments: Int["Segments"] = 96
        ) -> Geometry:

    # f06: transform original Front-plane outline into radial/axial coordinates.
    profile = m.polygon(points=[
        vector(0.16563334 * radial_scale, 0.10036433 * axial_scale, 0),
        vector(0.16563334 * radial_scale, 0.08392534 * axial_scale, 0),
        vector(0.15049714 * radial_scale, 0.08392534 * axial_scale, 0),
        vector(0.15049714 * radial_scale, 0.05580602 * axial_scale, 0),
        vector(0.12541428 * radial_scale, 0.03492212 * axial_scale, 0),
        vector(0.12541428 * radial_scale, 0.00259562 * axial_scale, 0),
        vector(0.13882064 * radial_scale, -0.00605647 * axial_scale, 0),
        vector(0.15611916 * radial_scale, -0.04715393 * axial_scale, 0),
        vector(0.16074035 * radial_scale, -0.04520880 * axial_scale, 0),
        vector(0.16544516 * radial_scale, -0.05638639 * axial_scale, 0),
        vector(0.15611916 * radial_scale, -0.06031184 * axial_scale, 0),
        vector(0.15611916 * radial_scale, -0.07700367 * axial_scale, 0),
        vector(0.17644492 * radial_scale, -0.08046451 * axial_scale, 0),
        vector(0.17446495 * radial_scale, -0.09209305 * axial_scale, 0),
        vector(0.16563334 * radial_scale, -0.09209305 * axial_scale, 0),
        vector(0.16563334 * radial_scale, -0.08435796 * axial_scale, 0),
        vector(0.14746990 * radial_scale, -0.08046451 * axial_scale, 0),
        vector(0.13492847 * radial_scale, -0.02119765 * axial_scale, 0),
        vector(0.10898069 * radial_scale, 0.00692167 * axial_scale, 0),
        vector(0.10249374 * radial_scale, 0.03028234 * axial_scale, 0),
        vector(0.04713847 * radial_scale, 0.03028234 * axial_scale, 0),
        vector(0.04713847 * radial_scale, 0.01816940 * axial_scale, 0),
        vector(0.03675935 * radial_scale, 0.01168033 * axial_scale, 0),
        vector(0.03675935 * radial_scale, 0.00086521 * axial_scale, 0),
        vector(0.03070487 * radial_scale, 0.00000000 * axial_scale, 0),
        vector(0.00000000 * radial_scale, 0.00000000 * axial_scale, 0),
        vector(0.00000000 * radial_scale, 0.01903461 * axial_scale, 0),
        vector(0.02854256 * radial_scale, 0.01903461 * axial_scale, 0),
        vector(0.02854256 * radial_scale, 0.03492212 * axial_scale, 0),
        vector(0.10552098 * radial_scale, 0.03492212 * axial_scale, 0),
        vector(0.10898069 * radial_scale, 0.04845174 * axial_scale, 0),
        vector(0.12238704 * radial_scale, 0.04845174 * axial_scale, 0),
        vector(0.13925310 * radial_scale, 0.06835156 * axial_scale, 0),
        vector(0.13925310 * radial_scale, 0.09517307 * axial_scale, 0),
        vector(0.15611916 * radial_scale, 0.09517307 * axial_scale, 0),
        vector(0.15611916 * radial_scale, 0.10036432 * axial_scale, 0)
    ])

    return m.revolve(profile=profile, segments=segments, __inline__=False, profile_mode="CONTOUR")

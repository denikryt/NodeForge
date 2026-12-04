from packages import modeling as m

def curved_duct_reducer(
        radius: Float["Inlet Radius"] = 2.6,
        wall: Float["Wall Thickness"] = 0.35,
        duct_span: Float["Duct Length"] = 18.0,
        bend_angle: Float["Bend Angle (rad)"] = 1.25,
        outlet_scale: Float["Outlet Scale"] = 0.58,
        segments: Int["Axial Segments"] = 60
        ) -> Geometry:

    area = m.profile_difference(a=m.circle(radius=radius, segments=48), b=m.circle(radius=radius - wall, segments=48))
    duct = m.extrude(profile=area, height=duct_span, segments=segments, profile_mode="REGION", __inline__=False, weld_distance=0.00001)
    duct = m.taper(geometry=duct, factor=outlet_scale, start=duct_span * 0.12, end=duct_span * 0.88, __inline__=False)

    inlet = m.translate(geometry=m.tube(outer_radius=radius * 1.16, inner_radius=radius - wall * 0.88, height=duct_span * 0.10, segments=48),
                         offset=vector(0, 0, duct_span * 0.055))
    outlet = m.translate(geometry=m.tube(outer_radius=radius * outlet_scale * 1.16, inner_radius=(radius - wall * 0.88) * outlet_scale,
                                 height=duct_span * 0.10, segments=48), offset=vector(0, 0, duct_span * 0.945))
    duct = join([duct, inlet, outlet])

    return m.bend(geometry=duct, angle=bend_angle, direction=(1, 0, 0), start=duct_span * 0.12, end=duct_span * 0.88, __inline__=False)

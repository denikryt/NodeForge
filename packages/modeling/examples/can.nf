from packages import modeling as m

def beverage_can(
        radius: Float["Radius"] = 3.3,
        height: Float["Height"] = 12.2,
        rim_size: Float["Rim Size"] = 0.14,
        tab_angle: Float["Tab Angle (rad)"] = 0.3
        ) -> Geometry:

    profile = m.polygon(points=[
        vector(0, rim_size, 0),
        vector(radius * 0.72, rim_size, 0),
        vector(radius * 0.92, 0, 0),
        vector(radius, rim_size * 2, 0),
        vector(radius, height - rim_size * 6, 0),
        vector(radius * 0.87, height - rim_size * 2.0, 0),
        vector(radius * 0.87, height - rim_size * 0.70, 0),
        vector(radius * 0.85, height - rim_size * 0.15, 0),
        vector(radius * 0.82, height - rim_size * 0.05, 0),
        vector(radius * 0.79, height - rim_size * 0.55, 0),
        vector(radius * 0.79, height - rim_size * 2, 0),
        vector(0, height - rim_size * 2, 0)
    ])
    body = m.revolve(profile=profile, segments=80, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)

    tab_outer = m.ellipse(width=radius * 0.75, height=radius * 0.43, segments=40)
    tab_inner = m.ellipse(width=radius * 0.46, height=radius * 0.24, segments=40)
    tab = m.extrude(profile=join([tab_outer, tab_inner]), height=rim_size * 0.58, __inline__=False, profile_mode="REGION", weld_distance=0.0001)
    tab = m.translate(geometry=tab, offset=vector(radius * 0.23, 0, height - rim_size * 1.8))
    tab = m.rotate(geometry=tab, angle=tab_angle)
    rivet = m.translate(geometry=m.cylinder(radius=rim_size * 0.85, height=rim_size * 1.2, segments=24), offset=vector(0, 0, height - rim_size * 1.5))

    return join([body, tab, rivet])

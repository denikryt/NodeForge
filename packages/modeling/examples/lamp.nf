from packages import modeling as m

def lamp(
        stem_h: Float["Stem Height"] = 30.0,
        shade_d: Float["Shade Diameter"] = 18.0,
        shade_h: Float["Shade Height"] = 12.0,
        wall: Float["Shade Wall"] = 0.15
        ) -> Geometry:

    base = m.cone(radius=7.0, height=2.0, top_radius=6.0)
    base = m.translate(geometry=base, offset=vector(0, 0, 1.0))
    stem = m.cylinder(radius=0.6, height=stem_h + 0.1)
    stem = m.attach(geometry=stem, target=base, offset=vector(0, 0, -0.1))
    r = shade_d * 0.5
    top = 2.0 + stem_h
    profile = m.polygon(points=[
        vector(r - wall, top, 0), vector(r, top, 0),
        vector(r * 0.5, top + shade_h, 0),
        vector(r * 0.5 - wall, top + shade_h, 0)
    ])
    shade = m.revolve(profile=profile, segments=96, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)

    return join([m.union(a=base, b=stem), shade])

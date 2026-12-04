from packages import modeling as m

def cone_dish(
        flange_r: Float["Flange Radius"] = 4.5,
        hub_r: Float["Hub Radius"] = 2.0,
        bore: Float["Bore Radius"] = 0.5,
        knurls: Int["Knurls"] = 24
        ) -> Geometry:

    # Chamfers and bore are included in the radial profile, rather than beveling Boolean topology.
    top = 2.0
    c = 0.05
    profile = m.polygon(points=[vector(bore, 0, 0), vector(hub_r, 0, 0), vector(hub_r, 1.2, 0), vector(flange_r, 1.2, 0), vector(flange_r, top - c, 0), vector(flange_r - c, top, 0), vector(hub_r + c, top, 0), vector(bore, bore, 0)])
    dish = m.revolve(profile=profile, segments=128, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)
    knurl = m.box(width=0.15, depth=0.2, height=0.12)
    knurl = m.translate(geometry=knurl, offset=vector(0, 0, top + 0.04))
    knurl_ring = m.circular_pattern(geometry=knurl, count=knurls, radius=flange_r - 0.15, realize=True)

    return m.union(a=dish, b=knurl_ring)

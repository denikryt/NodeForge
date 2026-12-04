from packages import modeling as m

def marquise_pendant(
        radius: Float["Outline Radius"] = 7.5,
        separation: Float["Circle Separation"] = 8.2,
        bezel: Float["Bezel Width"] = 0.65,
        rise: Float["Gem Height"] = 2.5,
        loop_radius: Float["Eyelet Radius"] = 1.2
        ) -> Geometry:

    circle = m.circle(radius=radius, segments=64)
    left = m.translate(geometry=circle, offset=vector(-separation * 0.5, 0, 0))
    right = m.translate(geometry=circle, offset=vector(separation * 0.5, 0, 0))
    outline = m.profile_intersection(a=left, b=right)
    backing = m.offset_profile(profile=outline, distance=bezel, segments=16)

    prism = m.extrude(profile=outline, height=rise * 1.8, profile_mode="REGION", __inline__=False, weld_distance=0.00001)
    prism = m.translate(geometry=prism, offset=vector(0, 0, bezel * 0.7))
    dome = m.scale(geometry=m.sphere(radius=1, segments=48, rings=24), factor=vector(radius * 0.83, radius * 1.25, rise))
    dome = m.translate(geometry=dome, offset=vector(0, 0, bezel * 0.7))
    gem = m.intersection(a=prism, b=dome)

    eyelet_region = m.fill_profile(profile=join([m.circle(radius=loop_radius, segments=48), m.circle(radius=loop_radius * 0.57, segments=40)]))
    end = m.anchor(geometry=backing, name="back")
    eyelet = m.translate(geometry=eyelet_region, offset=vector(0, end.y + loop_radius * 0.72, 0))
    backing = m.profile_union(a=backing, b=eyelet)
    setting = m.extrude(profile=backing, height=bezel, profile_mode="REGION", __inline__=False, weld_distance=0.00001)

    return join([setting, gem])

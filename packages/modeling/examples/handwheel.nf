from packages import modeling as m

def handwheel(
        wheel_radius: Float["Wheel Radius"] = 3.8,
        rim_radius: Float["Rim Section Radius"] = 0.45,
        spokes: Int["Spokes"] = 5,
        hub_radius: Float["Hub Radius"] = 0.85,
        wheel_angle: Float["Wheel Angle (rad)"] = 0.35
        ) -> Geometry:

    section = m.translate(geometry=m.circle(radius=rim_radius, segments=24), offset=vector(wheel_radius, 0, 0))
    rim = m.revolve(profile=section, segments=96, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    hub = m.tube(outer_radius=hub_radius, inner_radius=hub_radius * 0.42, height=rim_radius * 2.2, segments=64)
    spoke = m.box(width=wheel_radius - hub_radius * 0.75, depth=rim_radius * 1.05, height=rim_radius * 1.15)
    spoke = m.translate(geometry=spoke, offset=vector((wheel_radius + hub_radius * 0.75) * 0.5, 0, 0))
    arms = m.circular_pattern(geometry=spoke, count=spokes, radius=0.0, realize=True)
    wheel = m.union(a=rim, b=m.union(a=hub, b=arms))

    grip = m.cylinder(radius=rim_radius * 0.55, height=rim_radius * 3.0, segments=32)
    grip = m.translate(geometry=grip, offset=vector(wheel_radius, 0, rim_radius * 1.95))

    return m.rotate(geometry=join([wheel, grip]), angle=wheel_angle)

from packages import modeling as m
from packages import math

# Based on drysdam/blueprints: ball-joint-linkage.scad (ball2 and socket2).
def ball_joint_linkage(
        ball_d: Float["Ball Diameter"] = 12.0,
        rod_d: Float["Rod Diameter"] = 5.0,
        span: Float["Center Distance"] = 46.0,
        clearance: Float["Diametral Clearance"] = 0.25,
        gap: Float["Display Gap"] = 6.0
        ) -> Geometry:

    # Revolve a single continuous meridian of the two balls and stem.
    ball_r = ball_d * 0.5
    angle = math.acos(rod_d / ball_d)
    t = position().x * 66
    low_phi = -1.5707963267948966 + (angle + 1.5707963267948966) * t / 32
    high_phi = -angle + (angle + 1.5707963267948966) * (t - 33) / 32
    r = math.select(t < 32.5, ball_r * math.cos(low_phi), ball_r * math.cos(high_phi))
    r = math.select(t < 0.5, 0.0, math.select(t > 64.5, 0.0, r))
    z = math.select(t < 32.5, ball_r * math.sin(low_phi), span + ball_r * math.sin(high_phi))
    meridian = m.parametric_curve(count=66, position=vector(r, z, 0), closed=True)
    male = m.revolve(profile=meridian, segments=48, profile_mode="CONTOUR", __inline__=False, weld_distance=0.001)

    # Socket proportions, slotted opening and rounded end follow the reference.
    socket_w = ball_d * 1.5
    socket_h = ball_d * 1.75
    round_r = ball_d * 0.55
    housing = m.rotate(geometry=m.cylinder(radius=socket_w * 0.5, height=socket_h, segments=52), angle=0.013)
    stem_half = m.cylinder(radius=rod_d * 0.5, height=span * 0.5 + 1.0, segments=48)
    stem_half = m.translate(geometry=stem_half, offset=vector(0, 0, span * 0.25))
    stem_half = m.rotate(geometry=stem_half, angle=0.017)
    housing = m.union(a=housing, b=stem_half, solver="MANIFOLD")
    rounding = m.rotate(geometry=m.rotate(geometry=m.cylinder(radius=round_r, height=socket_w + 2.0, segments=44), angle=0.031),
                        angle=1.5707963267948966, axis=vector(0, 1, 0))
    bridge = m.box(width=socket_w * 2, depth=socket_w * 2, height=span + round_r)
    bridge = m.translate(geometry=bridge, offset=vector(0, 0, (span + round_r) * 0.5 - 0.6))
    housing = m.intersection(a=housing, b=m.union(a=rounding, b=bridge, solver="MANIFOLD"), solver="MANIFOLD")
    notch = m.box(width=ball_d * 0.75, depth=socket_w * 2, height=socket_h * 2)
    notch = m.translate(geometry=notch, offset=vector(0, 0, ball_d / 1.9 - socket_h))
    housing = m.difference(a=housing, b=notch, solver="MANIFOLD")
    socket = m.difference(a=housing, b=m.rotate(geometry=m.sphere(radius=(ball_d + clearance) * 0.5, segments=48, rings=24), angle=0.037), solver="MANIFOLD")
    other = m.rotate(geometry=socket, angle=3.141592653589793, axis=vector(0, 1, 0))
    other = m.translate(geometry=other, offset=vector(0, 0, span))
    female = m.union(a=socket, b=other, solver="MANIFOLD")

    return join([male, m.translate(geometry=female, offset=vector((ball_d + socket_w) * 0.5 + gap, 0, 0))])

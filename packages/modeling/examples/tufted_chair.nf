from packages import modeling as m
from packages import math
from packages import nodes

def tufted_chair(
        width: Float["Width"] = 5.2,
        depth: Float["Depth"] = 4.8,
        seat_z: Float["Seat Height"] = 4.3,
        dent: Float["Tuft Depth"] = 0.1
        ) -> Geometry:

    # Dynamic superellipse profile, reused for all upholstery sections.
    outline = m.superellipse(width=1.0, height=1.0, exponent=4.0, segments=96)
    s0 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 1, depth * 1, 1)), offset=vector(0, 0, seat_z + (-0.08)))
    s1 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.988, depth * 0.988, 1)), offset=vector(0, 0, seat_z + (0.15)))
    s2 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.954, depth * 0.95, 1)), offset=vector(0, 0.04, seat_z + (0.35)))
    s3 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.885, depth * 0.9, 1)), offset=vector(0, 0.08, seat_z + (0.55)))
    s4 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.65, depth * 0.7, 1)), offset=vector(0, 0.12, seat_z + (0.68)))
    s5 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.27, depth * 0.33, 1)), offset=vector(0, 0.18, seat_z + (0.76)))
    b0 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.85, 0.5, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0, seat_z + 0))
    b1 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.89, 0.6, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.06, seat_z + 1.2))
    b2 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.92, 0.64, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.14, seat_z + 2.4))
    b3 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.94, 0.66, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.24, seat_z + 3.5))
    b4 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.94, 0.7, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.5, seat_z + 4.3))
    b5 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.9, 0.48, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.75, seat_z + 4.6))
    b6 = m.translate(geometry=m.scale(geometry=outline, factor=vector(width * 0.78, 0.2, 1)), offset=vector(0, depth * 0.5 - 0.3 + 0.88, seat_z + 4.7))
    cushion = m.loft(sections=[s0, s1, s2, s3, s4, s5], segments=3, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    apron = m.translate(geometry=m.scale(geometry=m.extrude(profile=outline, height=0.6, profile_mode="CONTOUR", weld_distance=0.00001), factor=vector(width * 0.96, depth * 0.96, 1)), offset=vector(0, 0, seat_z - 0.68))
    leg0 = m.scale(geometry=outline, factor=vector(0.3, 0.3, 1))
    leg1 = m.translate(geometry=m.scale(geometry=outline, factor=vector(0.36, 0.36, 1)), offset=vector(0, 0.06, seat_z * 0.5))
    leg2 = m.translate(geometry=m.scale(geometry=outline, factor=vector(0.44, 0.44, 1)), offset=vector(0, 0.1, seat_z - 0.45))
    leg = m.loft(sections=[leg0, leg1, leg2], __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    legs = m.rectangular_pattern(geometry=leg, columns=2, rows=2, spacing_x=width - 1.0, spacing_y=depth - 1.0, realize=True)
    back = m.loft(sections=[b0, b1, b2, b3, b4, b5, b6], segments=10, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    p = position()
    cx = math.cos(p.x * (5.0 * pi / 2.0))
    cz = math.cos((p.z - seat_z) * (5.0 * pi / 2.0))
    pattern = math.pow((cx * cz + 1) * 0.5, 4.0)
    side_fade = math.abs(p.x) / (width * 0.4)
    side_fade = math.saturate(1.0 - side_fade)
    lower_fade = math.saturate((p.z - seat_z) / 0.6)
    upper_fade = math.saturate((seat_z + 3.8 - p.z) / 0.6)
    front_fade = math.saturate((depth * 0.5 - 0.1 - p.y) / 0.45)
    back = nodes.set_position(geometry=back, offset=vector(0, dent * pattern * side_fade * lower_fade * upper_fade * front_fade, 0))
    # Project the staggered lattice onto the deformed upholstery.
    row_a = nodes.grid(size_x=3.2, size_y=2.4, vertices_x=5, vertices_y=4).mesh
    row_a = m.translate(geometry=m.rotate(geometry=row_a, angle=(pi / 2.0), axis=vector(1, 0, 0)), offset=vector(0, -3.0, seat_z + 2.0))
    row_b = nodes.grid(size_x=2.4, size_y=1.6, vertices_x=4, vertices_y=3).mesh
    row_b = m.translate(geometry=m.rotate(geometry=row_b, angle=(pi / 2.0), axis=vector(1, 0, 0)), offset=vector(0, -3.0, seat_z + 2.0))
    lattice = join([row_a, row_b])
    button = m.scale(geometry=m.sphere(radius=1, segments=16, rings=8), factor=vector(0.08, 0.08, 0.025))
    buttons = m.snap_to_surface(points=lattice, target=back, direction=vector(0, 1, 0), max_distance=20.0, instance=button)
    buttons = nodes.realize_instances(geometry=buttons)
    upholstery = nodes.set_shade_smooth(geometry=join([cushion, apron, back]), shade_smooth=True)

    return join([upholstery, legs, buttons])

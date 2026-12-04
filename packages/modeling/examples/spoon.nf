from packages import modeling as m
from packages import math
from packages import nodes

def spoon(
        half_width: Float["Bowl Half Width"] = 2.1,
        half_length: Float["Bowl Half Length"] = 3.1,
        bowl_depth: Float["Bowl Depth"] = 1.3,
        wall: Float["Wall"] = 0.14,
        handle_len: Float["Handle Length"] = 13.5,
        rise: Float["Handle Rise"] = 1.6
        ) -> Geometry:

    # Two sampled quarter ellipses; inner arc traversed in reverse.
    i = index()
    j = math.select(i < 33 - i, i, 33 - i)
    theta = j * 0.09817477042468103
    inside = math.select(i >= 17, 1.0, 0.0)
    radial = (half_width - wall * inside) * math.sin(theta)
    axial = -(bowl_depth - wall * inside) * math.cos(theta)
    section = m.parametric_curve(count=34, position=vector(radial, axial, 0), closed=True)
    cup = m.revolve(profile=section, segments=64, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)
    cup = m.scale(geometry=cup, factor=vector(half_length / half_width, 1, 1))
    h0 = m.translate(geometry=m.ellipse(width=0.26, height=0.85, segments=24), offset=vector(-rise * 0.00000000, 0, handle_len * 0))
    h1 = m.translate(geometry=m.ellipse(width=0.28, height=1.2, segments=24), offset=vector(-rise * 0.15625000, 0, handle_len * 0.25))
    h2 = m.translate(geometry=m.ellipse(width=0.3, height=1.7, segments=24), offset=vector(-rise * 0.50000000, 0, handle_len * 0.5))
    h3 = m.translate(geometry=m.ellipse(width=0.31, height=2.2, segments=24), offset=vector(-rise * 0.84375000, 0, handle_len * 0.75))
    h4 = m.translate(geometry=m.ellipse(width=0.32, height=2.4, segments=24), offset=vector(-rise * 0.97715800, 0, handle_len * 0.91))
    h5 = m.translate(geometry=m.ellipse(width=0.31, height=2.1, segments=24), offset=vector(-rise * 0.99532800, 0, handle_len * 0.96))
    h6 = m.translate(geometry=m.ellipse(width=0.27, height=1.2, segments=24), offset=vector(-rise * 0.99970200, 0, handle_len * 0.99))
    h7 = m.translate(geometry=m.ellipse(width=0.22, height=0.2, segments=24), offset=vector(-rise * 1.00000000, 0, handle_len * 1))
    handle = m.loft(sections=[h0, h1, h2, h3, h4, h5, h6, h7], __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)
    handle = m.rotate(geometry=handle, angle=1.570796327, axis=vector(0, 1, 0))
    handle = m.translate(geometry=handle, offset=vector(half_length - 0.4, 0, -wall * 0.5))
    solid = m.union(a=cup, b=handle, solver="FLOAT")

    return nodes.merge_by_distance(geometry=solid, distance=0.0001)

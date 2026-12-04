from packages import modeling as m
from packages import nodes

def chain(
        pair_count: Int["Link Pairs"] = 4,
        link_length: Float["Link Length"] = 10.0,
        link_width: Float["Link Width"] = 4.8,
        wire_radius: Float["Wire Radius"] = 0.55,
        step: Float["Link Step"] = 6.9
        ) -> Geometry:

    path = m.rounded_rectangle(width=link_length, height=link_width, radius=link_width * 0.46, segments=12)
    link = m.sweep(profile=m.circle(radius=wire_radius, segments=16), path=path, cap=False, profile_mode="CONTOUR")
    a = m.linear_pattern(geometry=link, count=pair_count, offset=vector(step * 2, 0, 0), realize=True)
    b = m.rotate(geometry=link, angle=1.57079632679, axis=(1, 0, 0))
    b = m.translate(geometry=b, offset=vector(step, 0, 0))
    b = m.linear_pattern(geometry=b, count=pair_count, offset=vector(step * 2, 0, 0), realize=True)

    return join([a, b])

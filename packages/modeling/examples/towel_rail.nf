from packages import modeling as m
from packages import nodes

def towel_rail(
        span: Float["Bar Span"] = 54.0,
        radius: Float["Bar Radius"] = 0.5,
        standoff: Float["Wall Offset"] = 6.783
        ) -> Geometry:

    # Objaverse row 001c4307: round bar and mirrored bent brackets. Bracket shape inferred from the visible program fragment.
    bar = m.rotate(geometry=m.cylinder(radius=radius, height=span, segments=48), angle=1.570796327, axis=vector(0, 1, 0))
    bar = m.translate(geometry=bar, offset=vector(0, -standoff, 0))
    path = m.polyline(points=[
        vector(span / 2 - 0.3, -standoff, 0),
        vector(span / 2 + 1.8, -standoff, 0),
        vector(span / 2 + 1.8, -0.8, 0)
    ])
    path = nodes.fillet_curve(curve=path, radius=1.2, count=10, mode="Poly")
    support = m.sweep(profile=m.circle(radius=radius, segments=24), path=path, profile_mode="CONTOUR")
    plate = m.rotate(geometry=m.cylinder(radius=1.8, height=0.6, segments=48), angle=1.570796327, axis=vector(1, 0, 0))
    plate = m.translate(geometry=plate, offset=vector(span / 2 + 1.8, -0.4, 0))
    support = join([support, plate])

    return join([bar, support, m.mirror(geometry=support)])

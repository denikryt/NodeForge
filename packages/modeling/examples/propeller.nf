from packages import modeling as m
from packages import nodes

def propeller(
        blades: Int["Blades"] = 3,
        span: Float["Span"] = 1.2,
        chord: Float["Chord"] = 0.4,
        pitch_angle: Float["Pitch Angle"] = 0.48,
        hub_radius: Float["Hub Radius"] = 0.22
        ) -> Geometry:

    s0 = m.ellipse(width=chord * 0.52, height=0.10, segments=32)
    s1 = m.ellipse(width=chord, height=0.085, segments=32)
    s2 = m.ellipse(width=chord * 0.72, height=0.05, segments=32)
    s3 = m.ellipse(width=chord * 0.18, height=0.025, segments=32)
    s0 = m.transform(geometry=s0, translation=vector(hub_radius * 0.75, 0, 0), rotation=m.orient(direction=(1, 0, 0), up=(0, 1, 0), twist=pitch_angle * 1.3))
    s1 = m.transform(geometry=s1, translation=vector(hub_radius + span * 0.28, 0.02, 0), rotation=m.orient(direction=(1, 0, 0), up=(0, 1, 0), twist=pitch_angle))
    s2 = m.transform(geometry=s2, translation=vector(hub_radius + span * 0.75, 0.06, 0), rotation=m.orient(direction=(1, 0, 0), up=(0, 1, 0), twist=pitch_angle * 0.7))
    s3 = m.transform(geometry=s3, translation=vector(hub_radius + span, 0.10, 0), rotation=m.orient(direction=(1, 0, 0), up=(0, 1, 0), twist=pitch_angle * 0.5))
    blade = m.loft(sections=[s0, s1, s2, s3], segments=8, __inline__=False, profile_mode="CONTOUR")
    wheel = m.circular_pattern(geometry=blade, count=blades, radius=0.0, realize=True)
    hub = m.tube(outer_radius=hub_radius, inner_radius=hub_radius * 0.32, height=0.25, segments=64)

    return m.union(a=hub, b=wheel, solver="EXACT")

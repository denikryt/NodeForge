from packages import modeling as m
from packages import math

def hairpin_edge_clip(
        gap: Float["Grip Gap"] = 1.2,
        arm_length: Float["Grip Length"] = 3.0,
        extension: Float["Arm Extension"] = 1.2,
        width: Float["Clip Width"] = 2.8,
        wall: Float["Wall Thickness"] = 0.35,
        samples: Int["Fold Samples"] = 24
        ) -> Geometry:

    radius = (gap + wall) * 0.5
    i = position().x * (samples + 1)
    t = math.min(math.max((i - 1) / (samples - 1), 0.0), 1.0)
    angle = t * 3.141592653589793
    x = -radius * math.cos(angle)
    y = radius * math.sin(angle) - arm_length * math.max(1 - i, 0.0) - (arm_length + extension) * math.max(i - samples, 0.0)

    path = m.parametric_curve(count=samples + 2, position=vector(x, y, 0), __inline__=False)
    profile = m.stroke(path=path, width=wall, join="ROUND", cap="BUTT", __inline__=False)

    return m.extrude(profile=profile, height=width, profile_mode="REGION", __inline__=False)

from packages import modeling as m
from packages import math

def bellows(
        folds: Int["Folds"] = 6,
        pitch: Float["Pitch"] = 2.2,
        radius: Float["Root Radius"] = 4.8,
        depth: Float["Fold Depth"] = 1.3,
        wall: Float["Wall"] = 0.45
        ) -> Geometry:

    # Two sampled radial/axial contours, connected at both ends.
    steps = folds * 12
    n = steps + 1
    i = index()
    j = math.select(i < n, i, 2 * n - 1 - i)
    h = j / 12.0
    ripple = (1.0 - math.cos(h * 6.283185307179586)) * 0.5
    inner = math.select(i >= n, 1.0, 0.0)
    rad = radius + depth * ripple - wall * inner
    profile = m.parametric_curve(count=n * 2, position=vector(rad, h * pitch, 0), closed=True)

    return m.revolve(profile=profile, segments=48, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)

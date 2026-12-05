from packages import modeling as m
from packages import math

# Based on CadQuery: The Classic OCC Bottle. Arc geometry scaled 3x.
def occ_bottle(
        width: Float["Body Width"] = 60.0,
        end_depth: Float["End Depth"] = 18.0,
        sag: Float["Arc Sagitta"] = 9.0,
        height: Float["Body Height"] = 90.0,
        neck_r: Float["Neck Radius"] = 9.0,
        neck_h: Float["Neck Height"] = 6.0,
        wall: Float["Wall Thickness"] = 0.9
        ) -> Geometry:

    # Two circular arcs and two straight end segments, as in the source.
    half = width * 0.5
    radius = (half * half + sag * sag) / (2 * sag)
    t = position().x * 4
    x_arc = half * (1 - 2 * t)
    y_arc = end_depth * 0.5 + sag - radius + math.sqrt(radius * radius - x_arc * x_arc)
    x_bottom = half * (2 * (t - 2) - 1)
    y_bottom = -(end_depth * 0.5 + sag - radius + math.sqrt(radius * radius - x_bottom * x_bottom))
    x = math.select(t < 1, x_arc, math.select(t < 2, -half, math.select(t < 3, x_bottom, half)))
    y = math.select(t < 1, y_arc, math.select(t < 2, end_depth * (1.5 - t), math.select(t < 3, y_bottom, end_depth * (t - 3.5))))
    outline = m.parametric_curve(count=128, position=vector(x, y, 0), closed=True)
    body = m.extrude(profile=outline, height=height, profile_mode="CONTOUR", weld_distance=0.001)
    neck = m.cylinder(radius=neck_r, height=neck_h + wall, segments=64)
    neck = m.translate(geometry=neck, offset=vector(0, 0, height + (neck_h - wall) * 0.5))
    outer = m.union(a=body, b=neck)

    return m.shell(geometry=outer, thickness=wall, open_faces=position().z > height + neck_h - wall * 0.1,
                   __inline__=False)

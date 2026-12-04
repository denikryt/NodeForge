from packages import modeling as m
from packages import math

# Based on the published two-part mold generator pattern by Jason Webb,
# using the solid master from the CadQuery Classic OCC Bottle.
def bottle_casting_mold(
        width: Float["Bottle Width"] = 60.0,
        end_depth: Float["End Depth"] = 18.0,
        sag: Float["Arc Sagitta"] = 9.0,
        height: Float["Bottle Body Height"] = 90.0,
        neck_r: Float["Neck Radius"] = 9.0,
        neck_h: Float["Neck Height"] = 6.0,
        clearance: Float["Master Clearance"] = 1.0,
        voxel: Float["Voxel Size"] = 1.5,
        border: Float["Mold Border"] = 14.0,
        gap: Float["Display Gap"] = 12.0
        ) -> Geometry:

    half = width * 0.5
    radius = (half * half + sag * sag) / (2 * sag)
    t = position().x * 4
    x_arc = half * (1 - 2 * t)
    y_arc = end_depth * 0.5 + sag - radius + math.sqrt(radius * radius - x_arc * x_arc)
    xb = half * (2 * (t - 2) - 1)
    yb = -(end_depth * 0.5 + sag - radius + math.sqrt(radius * radius - xb * xb))
    x = math.select(t < 1, x_arc, math.select(t < 2, -half, math.select(t < 3, xb, half)))
    y = math.select(t < 1, y_arc, math.select(t < 2, end_depth * (1.5 - t), math.select(t < 3, yb, end_depth * (t - 3.5))))
    outline = m.parametric_curve(count=128, position=vector(x, y, 0), closed=True)
    master = m.extrude(profile=outline, height=height, profile_mode="CONTOUR", weld_distance=0.001)
    neck = m.translate(geometry=m.cylinder(radius=neck_r, height=neck_h + 2.0, segments=64),
                       offset=vector(0, 0, height + neck_h * 0.5 - 1.0))
    master = m.union(a=master, b=neck)
    cavity = m.offset_solid(geometry=master, distance=clearance, voxel_size=voxel, __inline__=False)

    mold_w = width + 2 * border
    mold_d = end_depth + 2 * sag + 2 * border
    mold_h = height + neck_h + 2 * border
    block = m.translate(geometry=m.box(width=mold_w, depth=mold_d, height=mold_h), offset=vector(0, 0, (height + neck_h) * 0.5))
    block = m.difference(a=block, b=cavity)
    block = m.hole(geometry=block, radius=neck_r * 0.4, depth=border * 2,
                   origin=vector(0, 0, height + neck_h - border * 0.3), segments=48)
    # Parting plane is parallel to the bottle's broad faces.
    parts = m.split(geometry=block, normal=vector(0, 1, 0), __inline__=False)
    pin_r = border * 0.25
    peg = m.cylinder(radius=pin_r, height=border * 0.55, segments=32)
    peg = m.rotate(geometry=peg, angle=1.5707963267948966, axis=vector(1, 0, 0))
    peg = m.translate(geometry=peg, offset=vector(0, border * 0.12, 0))
    pegs = m.rectangular_pattern(geometry=peg, columns=2, rows=1, spacing_x=width + border, spacing_y=1000.0, realize=True)
    pegs = join([m.translate(geometry=pegs, offset=vector(0, 0, border * 0.6)),
                 m.translate(geometry=pegs, offset=vector(0, 0, height + neck_h - border * 0.6))])
    lower = m.union(a=parts.negative, b=pegs)
    socket = m.offset_solid(geometry=pegs, distance=clearance, voxel_size=voxel * 0.5, __inline__=False)
    upper = m.difference(a=parts.positive, b=socket)

    lower = m.rotate(geometry=lower, angle=1.5707963267948966, axis=vector(1, 0, 0))
    upper = m.rotate(geometry=upper, angle=-1.5707963267948966, axis=vector(1, 0, 0))
    return join([lower, m.translate(geometry=upper, offset=vector(mold_w + gap, 0, 0))])

from packages import modeling as m
from packages import math
from packages import nodes

def fork(
        head_len: Float["Head Length"] = 4.8,
        head_w: Float["Head Width"] = 2.5,
        gap: Float["Tine Gap"] = 0.22,
        root_len: Float["Tine Root"] = 1.7,
        bend_r: Float["Bend Radius"] = 14.0,
        handle_len: Float["Handle Length"] = 13.5,
        rise: Float["Handle Rise"] = 1.6,
        wall: Float["Thickness"] = 0.22
        ) -> Geometry:

    # A single outline with four tines and handle; avoids Boolean stitching of thin solids.
    profile = m.polygon(points=[
        vector((-head_len), -head_w / 2 + 0.1, 0),
        vector(-head_len + 0.2, -head_w / 2, 0),
        vector(0, -head_w / 2 + 0.3, 0),
        vector(1.2, -0.45, 0),
        vector(handle_len * 0.35, -0.7, 0),
        vector(handle_len * 0.75, -1.1, 0),
        vector(handle_len - 0.8, -1.2, 0),
        vector(handle_len - 0.8 + 0.8 * 0.382683432, 1.2 * -0.923879533, 0),
        vector(handle_len - 0.8 + 0.8 * 0.707106781, 1.2 * -0.707106781, 0),
        vector(handle_len - 0.8 + 0.8 * 0.923879533, 1.2 * -0.382683432, 0),
        vector(handle_len - 0.8 + 0.8 * 1.000000000, 1.2 * 0.000000000, 0),
        vector(handle_len - 0.8 + 0.8 * 0.923879533, 1.2 * 0.382683432, 0),
        vector(handle_len - 0.8 + 0.8 * 0.707106781, 1.2 * 0.707106781, 0),
        vector(handle_len - 0.8 + 0.8 * 0.382683432, 1.2 * 0.923879533, 0),
        vector(handle_len - 0.8 + 0.8 * 0.000000000, 1.2 * 1.000000000, 0),
        vector(handle_len * 0.75, 1.1, 0),
        vector(handle_len * 0.35, 0.7, 0),
        vector(1.2, 0.45, 0),
        vector(0, head_w / 2 - 0.3, 0),
        vector(-head_len + 0.2, head_w / 2, 0),
        vector(-head_len, head_w / 2 - 0.1, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.75) + gap / 2, 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.75) + gap / 2, 0),
        vector(-root_len, (-head_w / 2 + head_w * 0.75), 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.75) - gap / 2, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.75) - gap / 2, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.5) + gap / 2, 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.5) + gap / 2, 0),
        vector(-root_len, (-head_w / 2 + head_w * 0.5), 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.5) - gap / 2, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.5) - gap / 2, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.25) + gap / 2, 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.25) + gap / 2, 0),
        vector(-root_len, (-head_w / 2 + head_w * 0.25), 0),
        vector(-root_len - 0.1, (-head_w / 2 + head_w * 0.25) - gap / 2, 0),
        vector(-head_len, (-head_w / 2 + head_w * 0.25) - gap / 2, 0)
    ])
    solid = m.translate(geometry=m.extrude(profile=profile, height=wall, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001), offset=vector(0, 0, -wall / 2))
    solid = nodes.triangulate(mesh=solid)
    solid = nodes.subdivide_mesh(mesh=solid, level=3)
    p = position()
    q = math.min(p.x, 0.0)
    z = q * q / (2 * bend_r) + rise * math.smoothstep(0.0, handle_len, p.x)

    return m.displace(geometry=solid, offset=vector(0, 0, z))

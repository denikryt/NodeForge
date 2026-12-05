from packages import modeling as m
from packages import math

def forged_wrench_shadow_tray(
        head_spacing: Float["Wrench Head Spacing"] = 14.0,
        head_radius: Float["Head Radius"] = 1.8,
        jaw_width: Float["Jaw Width"] = 1.9,
        tool_thickness: Float["Tool Thickness"] = 0.8,
        tray_margin: Float["Tray Margin"] = 1.2,
        base_thickness: Float["Base Thickness"] = 0.5,
        clearance: Float["Clearance"] = 0.15,
        show_wrench: Bool["Show Wrench"] = False
        ) -> Geometry:

    # A single forged outline: rounded heads, tangent shoulders and a slim grip.
    half = head_spacing * 0.5
    r = head_radius
    t = position().x * 10.0
    s = math.select(t < 5.0, t, 10.0 - t)

    a = pi - 2.0 * pi / 3.0 * s
    ring_x = -half + r * math.cos(a)
    ring_y = r * math.sin(a)

    u = s - 1.0
    blend = u * u * (3.0 - 2.0 * u)
    left_x = -half + r * (0.5 + 1.6 * u)
    left_y = r * (0.8660254 + (0.39 - 0.8660254) * blend
        - 0.9237604 * u * (1.0 - u) * (1.0 - u))

    v = s - 2.0
    grip_x = -half + 2.1 * r + (head_spacing - 4.2 * r) * v
    bulge = math.sin(pi * v)
    grip_y = r * (0.39 + 0.045 * bulge * bulge)

    u = s - 3.0
    blend = u * u * (3.0 - 2.0 * u)
    right_x = half - r * (2.1 - 1.575 * u)
    right_y = r * (0.39 + (0.9006664 - 0.39) * blend
        - 0.9006664 * u * u * (1.0 - u))

    a = 2.0 * pi / 3.0 * (5.0 - s)
    jaw_x = half + 1.05 * r * math.cos(a)
    jaw_y = 1.04 * r * math.sin(a)

    x = math.select(s < 1.0, ring_x, math.select(s < 2.0, left_x,
        math.select(s < 3.0, grip_x, math.select(s < 4.0, right_x, jaw_x))))
    y = math.select(s < 1.0, ring_y, math.select(s < 2.0, left_y,
        math.select(s < 3.0, grip_y, math.select(s < 4.0, right_y, jaw_y))))
    outline = m.parametric_curve(count=120, position=vector(x, math.select(t < 5.0, y, -y), 0),
        closed=True, __inline__=False)

    # The ring end uses a twelve-point opening, not a circular bore.
    angle = position().x * tau
    radius = jaw_width * (0.5176381 + 0.0597122 * (0.5 + 0.5 * math.cos(12.0 * angle)))
    ring_bore = m.parametric_curve(count=24,
        position=vector(-half + radius * math.cos(angle), radius * math.sin(angle), 0),
        closed=True)

    # Flat wrench jaws and the angled hexagonal throat.
    mouth = m.polygon(points=[
        vector(-jaw_width / math.sqrt(3.0), 0, 0),
        vector(-jaw_width / (2.0 * math.sqrt(3.0)), jaw_width * 0.5, 0),
        vector(r * 2.0, jaw_width * 0.5, 0),
        vector(r * 2.0, -jaw_width * 0.5, 0),
        vector(-jaw_width / (2.0 * math.sqrt(3.0)), -jaw_width * 0.5, 0)
    ])
    mouth = m.rotate(geometry=mouth, angle=pi / 12.0)
    mouth = m.translate(geometry=mouth, offset=vector(half, 0, 0))

    profile = m.profile_difference(a=outline, b=mouth, __inline__=False)
    profile = m.profile_difference(a=profile, b=ring_bore, __inline__=False)
    wrench = m.extrude(profile=profile, height=tool_thickness, profile_mode="REGION", __inline__=False)
    wrench = m.translate(geometry=wrench, offset=vector(0, 0, -tool_thickness * 0.5))
    # The central forged shank is thinner than the two working heads.
    shoulder = math.clamp((math.abs(position().x) - (half - 2.3 * r)) / (1.7 * r), 0.0, 1.0)
    thickness_factor = 0.70 + 0.30 * shoulder * shoulder * (3.0 - 2.0 * shoulder)
    wrench = m.displace(geometry=wrench, offset=vector(0, 0, position().z * (thickness_factor - 1.0)))

    # Derive the pocket from the finished 3D tool; no separately drawn outline.
    footprint = m.project_profile(geometry=wrench, __inline__=False)
    border = m.profile_boundary(profile=footprint)
    allowance = m.stroke(path=border, width=clearance * 2.0, join="ROUND", cap="ROUND",
        segments=16, __inline__=False)
    footprint = m.profile_union(a=footprint, b=allowance, __inline__=False)

    # Finger relief across the handle allows lifting the tool out of the tray.
    relief = m.ellipse(width=head_radius * 2.0, height=head_radius * 2.3, segments=32)
    footprint = m.profile_union(a=footprint, b=relief, __inline__=False)

    outline = m.rounded_rectangle(width=head_spacing + 2.0 * (head_radius * 1.05 + tray_margin),
        height=2.0 * (head_radius * 1.04 + tray_margin), radius=tray_margin * 0.65, segments=8)
    blank = m.extrude(profile=outline, height=base_thickness + tool_thickness,
        profile_mode="CONTOUR", __inline__=False)
    cutter = m.extrude(profile=footprint, height=tool_thickness * 2.0,
        profile_mode="REGION", __inline__=False)
    cutter = m.translate(geometry=cutter, offset=vector(0, 0, base_thickness))
    tray = m.difference(a=blank, b=cutter)

    if show_wrench:
        # Display the source tool beside its matching pocket.
        wrench = m.translate(geometry=wrench, offset=vector(0,
            2.0 * (head_radius + tray_margin), tool_thickness * 0.5))
        result = join([tray, wrench])
    else:
        result = tray

    return result

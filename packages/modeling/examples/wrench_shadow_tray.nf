from packages import modeling as m

def wrench_shadow_tray(
        head_spacing: Float["Wrench Head Spacing"] = 14.0,
        head_radius: Float["Head Radius"] = 1.8,
        jaw_width: Float["Jaw Width"] = 1.9,
        tool_thickness: Float["Tool Thickness"] = 0.8,
        tray_margin: Float["Tray Margin"] = 1.2,
        base_thickness: Float["Base Thickness"] = 0.5,
        clearance: Float["Clearance"] = 0.15,
        show_wrench: Bool["Show Wrench"] = False
        ) -> Geometry:

    # A combination wrench with a raised ring head and an open jaw.
    half = head_spacing * 0.5
    handle = m.box(width=head_spacing - head_radius * 1.3, depth=head_radius * 0.82,
        height=tool_thickness * 0.65)
    handle = m.translate(geometry=handle, offset=vector(head_radius * 0.2, 0, 0))
    ring = m.tube(outer_radius=head_radius, inner_radius=jaw_width * 0.5,
        height=tool_thickness, segments=48)
    ring = m.translate(geometry=ring, offset=vector(-half, 0, tool_thickness * 0.15))
    jaw = m.cylinder(radius=head_radius, height=tool_thickness, segments=48)
    opening = m.box(width=head_radius * 2.0, depth=jaw_width, height=tool_thickness * 3.0)
    opening = m.translate(geometry=opening, offset=vector(head_radius * 1.2, 0, 0))
    jaw = m.difference(a=jaw, b=opening)
    jaw = m.translate(geometry=jaw, offset=vector(half, 0, 0))
    wrench = m.union(a=m.union(a=handle, b=ring, solver="MANIFOLD"),
        b=jaw, solver="MANIFOLD")

    # Derive the pocket from the finished 3D tool; no separately drawn outline.
    footprint = m.project_profile(geometry=wrench, __inline__=False)
    footprint = m.offset_profile(profile=footprint, distance=clearance, segments=16,
        __inline__=False)

    # Finger relief across the handle allows lifting the tool out of the tray.
    relief = m.ellipse(width=head_radius * 2.0, height=head_radius * 2.3, segments=32)
    footprint = m.profile_union(a=footprint, b=relief, __inline__=False)

    outline = m.rounded_rectangle(width=head_spacing + 2.0 * (head_radius + tray_margin),
        height=2.0 * (head_radius + tray_margin), radius=tray_margin * 0.65, segments=8)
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

from packages import modeling as m
from packages import math
from packages import nodes

def boat_hull_frames(
        hull_length: Float["Hull Length"] = 6.0,
        beam: Float["Beam"] = 1.8,
        hull_depth: Float["Hull Depth"] = 0.85,
        frame_count: Int["Frame Count"] = 9,
        frame_depth: Float["Frame Depth"] = 0.12,
        frame_thickness: Float["Frame Thickness"] = 0.06,
        transverse_samples: Int["Transverse Samples"] = 49,
        longitudinal_samples: Int["Longitudinal Samples"] = 65,
        show_skin: Bool["Show Hull Skin"] = False,
        skin_thickness: Float["Skin Thickness"] = 0.025
        ) -> Geometry:

    p = position()
    angle = (p.x - 0.5) * 3.141592653589793
    fullness = 4.0 * p.y * (1.0 - p.y)
    breadth = beam * 0.5 * fullness ** 0.85
    rocker = hull_depth * 0.28 * (1.0 - fullness)
    cross_section = fullness * math.cos(angle) + (1.0 - fullness) * (1.0 - math.abs(math.sin(angle)))
    hull = m.parametric_surface(
        count_u=transverse_samples,
        count_v=longitudinal_samples,
        position=vector(breadth * math.sin(angle),
                        rocker - hull_depth * (0.45 + 0.55 * fullness) * cross_section,
                        (p.y - 0.5) * hull_length)
    )

    # Weld both sides along the shared bow and stern stems.
    hull = nodes.merge_by_distance(geometry=hull, distance=0.00001)

    # Longitudinal members connect the station frames.
    keel_path = m.section(geometry=hull, normal=(1, 0, 0), __inline__=False)
    keel_path = nodes.resample_curve(curve=keel_path, count=longitudinal_samples)
    keel_path = m.displace(geometry=keel_path, offset=vector(0, frame_depth * 0.5 * (1.0 - (2.0 * p.z / hull_length) ** 2), 0))
    keel = m.sweep(profile=m.circle(radius=frame_depth * 0.35, segments=12),
        path=keel_path, profile_mode="CONTOUR")

    t = p.x
    rail_fullness = 4.0 * t * (1.0 - t)
    rail_breadth = beam * 0.5 * rail_fullness ** 0.85
    rail_rocker = hull_depth * 0.28 * (1.0 - rail_fullness)
    rail_path = m.parametric_curve(count=longitudinal_samples,
        position=vector(rail_breadth * (1.0 - frame_depth / beam),
                        rail_rocker - frame_depth * 0.35 * rail_fullness,
                        (t - 0.5) * hull_length))
    rail = m.sweep(profile=m.circle(radius=frame_depth * 0.28, segments=12),
        path=rail_path, profile_mode="CONTOUR")
    opposite = m.mirror(geometry=rail, normal=(1, 0, 0))
    # Extract frames from the hull, not from an independently defined profile.
    frames = nodes.delete_geometry(geometry=hull, selection=True)
    for i in range(frame_count):
        station = hull_length * (-0.4 + 0.8 * i / max(frame_count - 1, 1))
        contour = m.section(geometry=hull, origin=vector(0, 0, station), __inline__=False)
        contour = nodes.resample_curve(curve=contour, count=transverse_samples)
        contour = m.translate(geometry=contour, offset=vector(0, 0, -station))
        profile = nodes.set_spline_cyclic(geometry=contour, cyclic=True)
        # The smaller profile rises above the sheer line to leave the top open.
        opening = m.scale(geometry=profile,
            factor=vector(1.0 - 2.0 * frame_depth / beam, 1.0, 1.0))
        opening = m.translate(geometry=opening, offset=vector(0, frame_depth, 0))
        region = m.profile_difference(a=profile, b=opening)
        rib = m.extrude(profile=region, height=frame_thickness, profile_mode="REGION", __inline__=False)
        rib = m.translate(geometry=rib, offset=vector(0, 0, station - frame_thickness * 0.5))
        frames = join([frames, rib])

    # Simplified assembly: longitudinal members overlap the frames at their joints.
    structure = join([frames, keel, rail, opposite])
    skin = m.solidify(geometry=hull, thickness=skin_thickness, offset=1.0, __inline__=False)
    if show_skin:
        result = join([structure, skin])
    else:
        result = structure

    return m.rotate(geometry=result, axis=(1, 0, 0), angle=1.5707963267948966)

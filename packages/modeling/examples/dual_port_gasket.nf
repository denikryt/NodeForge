from packages import modeling as m
from packages import nodes

def dual_port_gasket(
        port_radius: Float["Port Radius"] = 2.8,
        spacing: Float["Port Spacing"] = 7.5,
        margin: Float["Edge Margin"] = 1.2,
        thickness: Float["Thickness"] = 0.35,
        bolt_radius: Float["Bolt Radius"] = 0.55
        ) -> Geometry:

    lobe = m.circle(radius=port_radius + margin, segments=40)
    left = m.translate(geometry=lobe, offset=vector(-spacing * 0.5, 0, 0))
    right = m.translate(geometry=lobe, offset=vector(spacing * 0.5, 0, 0))
    footprint = m.profile_union(a=left, b=right)
    outline = m.offset_profile(profile=footprint, distance=margin, segments=16)

    port = m.circle(radius=port_radius, segments=48)
    ports = m.linear_pattern(geometry=port, count=2, offset=vector(spacing, 0, 0), realize=True)
    ports = m.translate(geometry=ports, offset=vector(-spacing * 0.5, 0, 0))
    bolts = m.rectangular_pattern(geometry=m.circle(radius=bolt_radius, segments=24), columns=2, rows=2,
                                  spacing_x=spacing, spacing_y=2 * (port_radius + margin * 0.9), realize=True)
    area = m.profile_difference(a=outline, b=join([ports, bolts]))
    sheet = m.extrude(profile=area, height=thickness, profile_mode="REGION", __inline__=False, weld_distance=0.00001)

    seal = m.offset_profile(profile=ports, distance=thickness * 0.65, segments=16)
    bead_path = nodes.resample_curve(curve=m.profile_boundary(profile=seal), count=64)
    bead_path = m.translate(geometry=bead_path, offset=vector(0, 0, thickness))
    bead = m.sweep(profile=m.circle(radius=thickness * 0.27, segments=12), path=bead_path, cap=False)

    return join([sheet, bead])

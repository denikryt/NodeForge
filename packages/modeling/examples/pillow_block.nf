from packages import modeling as m
from packages import nodes

def pillow_block(
        scale_factor: Float["Size Factor"] = 1.0,
        bore: Float["Bore Radius"] = 0.2540422
        ) -> Geometry:

    # CADFS/Zero-To-CAD f29: tube, base plate, tapered gusset.
    r = 0.3861544
    x = 0.5834907
    t = 0.254
    h = 0.8255
    tube = m.translate(geometry=m.cylinder(radius=r, height=h, segments=96), offset=vector(x, 0, h * 0.5))
    plate = m.translate(geometry=m.box(width=x * 2, depth=r * 2, height=t), offset=vector(0, 0, t * 0.5))
    rib_profile = m.polygon(points=[vector(-0.364, 0.12, 0), vector(0.47, 0.12, 0), vector(0.47, 0.53848, 0), vector(0.2003, 0.53848, 0), vector(-0.364, t, 0)])
    rib = m.rotate(geometry=m.extrude(profile=rib_profile, height=0.0958033, profile_mode="CONTOUR", weld_distance=0.00001), angle=1.570796327, axis=vector(1, 0, 0))
    rib = m.translate(geometry=rib, offset=vector(0, 0.04790165, 0))
    solid = m.union(a=m.union(a=tube, b=plate), b=rib)
    solid = m.hole(geometry=solid, radius=bore, depth=h * 3, origin=vector(x, 0, -h), segments=96)
    solid = nodes.merge_by_distance(geometry=solid, distance=0.00001)

    return m.scale(geometry=solid, factor=vector(scale_factor, scale_factor, scale_factor))

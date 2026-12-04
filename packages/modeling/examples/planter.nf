from packages import modeling as m
from packages import nodes

def planter(
        radius: Float["Rim Radius"] = 5.2,
        height: Float["Height"] = 7.5,
        wall: Float["Wall"] = 0.45,
        drains: Int["Perimeter Drain Holes"] = 6
        ) -> Geometry:

    r0 = radius * 0.64
    profile = m.polygon(points=[vector(wall * 0.65, 0, 0), vector(r0, 0, 0), vector(radius * 0.96, height - wall * 2, 0), vector(radius, height - wall * 2, 0), vector(radius, height, 0), vector(radius - wall, height, 0), vector(radius * 0.96 - wall, height - wall * 2, 0), vector(r0 - wall, wall * 1.5, 0), vector(wall * 0.65, wall * 1.5, 0)])
    pot = m.revolve(profile=profile, segments=96, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    hole = m.translate(geometry=m.cylinder(radius=wall * 0.65, height=wall * 5, segments=32), offset=vector(0, 0, wall * 0.5))
    holes = m.circular_pattern(geometry=hole, count=drains, radius=r0 * 0.60, realize=True)

    return m.difference(a=pot, b=holes, solver="FLOAT")

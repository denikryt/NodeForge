from packages import modeling as m
from packages import nodes

def pipe_elbow(
        bend_radius: Float["Bend Radius"] = 8.0,
        tube_radius: Float["Tube Radius"] = 2.0,
        wall: Float["Wall"] = 0.35,
        bend_angle: Float["Bend Angle"] = 1.57079632679
        ) -> Geometry:

    outer = m.translate(geometry=m.circle(radius=tube_radius, segments=40), offset=vector(bend_radius, 0, 0))
    inner = m.translate(geometry=m.circle(radius=tube_radius - wall, segments=40), offset=vector(bend_radius, 0, 0))
    area = join([outer, inner])

    return m.revolve(profile=area, angle=bend_angle, segments=48, profile_mode="REGION", __inline__=False, weld_distance=0.00001)

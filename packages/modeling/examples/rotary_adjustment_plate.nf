from packages import modeling as m
from packages import nodes

def rotary_adjustment_plate(
        radius: Float["Plate Radius"] = 5.0,
        thickness: Float["Plate Thickness"] = 0.6,
        pivot_radius: Float["Pivot Hole Radius"] = 0.8,
        slot_radius: Float["Slot Path Radius"] = 3.5,
        slot_width: Float["Slot Width"] = 0.7,
        sweep_angle: Float["Slot Sweep (rad)"] = 1.45,
        slot_samples: Int["Slot Path Samples"] = 32
        ) -> Geometry:

    path = nodes.arc(radius=slot_radius, start_angle=-sweep_angle * 0.5,
        sweep_angle=sweep_angle, resolution=slot_samples)
    opposite = m.rotate(geometry=path, angle=3.141592653589793)
    slots = m.stroke(path=join([path, opposite]), width=slot_width,
        join="ROUND", cap="ROUND", __inline__=False)

    plate = m.circle(radius=radius, segments=96)
    plate = m.profile_difference(a=plate, b=slots, __inline__=False)
    plate = m.profile_difference(a=plate, b=m.circle(radius=pivot_radius, segments=48),
        __inline__=False)

    return m.extrude(profile=plate, height=thickness, profile_mode="REGION", __inline__=False)

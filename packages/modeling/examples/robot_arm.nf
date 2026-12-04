from packages import modeling as m
from packages import math

def robot_arm(
        lower_length: Float["Upper Arm Length"] = 0.85,
        upper_length: Float["Forearm Length"] = 0.70,
        shoulder_angle: Float["Shoulder Angle (rad)"] = 0.38,
        elbow_angle: Float["Elbow Angle (rad)"] = 0.92,
        base_angle: Float["Base Angle (rad)"] = 0.32,
        jaw_gap: Float["Gripper Gap"] = 0.11
        ) -> Geometry:

    base = m.translate(geometry=m.cylinder(radius=0.26, height=0.12, segments=48), offset=vector(0, 0, 0.06))
    pedestal = m.translate(geometry=m.cylinder(radius=0.16, height=0.22, segments=48), offset=vector(0, 0, 0.222))
    shoulder = m.frame(origin=vector(0, 0, 0.36),
                       direction=vector(math.sin(shoulder_angle), 0, math.cos(shoulder_angle)), up=(0, 1, 0))
    elbow_local = m.frame(origin=vector(0, 0, lower_length),
                          direction=vector(math.sin(elbow_angle), 0, math.cos(elbow_angle)), up=(0, 1, 0))
    elbow = m.compose_frames(parent_origin=shoulder.origin, parent_rotation=shoulder.rotation, local_origin=elbow_local.origin, local_rotation=elbow_local.rotation)

    link = m.fillet(geometry=m.box(width=0.16, depth=0.18, height=lower_length), radius=0.026, segments=3)
    link = m.translate(geometry=link, offset=vector(0, 0, lower_length * 0.5))
    link = m.transform(geometry=link, translation=shoulder.origin, rotation=shoulder.rotation)
    forearm = m.fillet(geometry=m.box(width=0.13, depth=0.15, height=upper_length), radius=0.022, segments=3)
    forearm = m.translate(geometry=forearm, offset=vector(0, 0, upper_length * 0.5))
    forearm = m.transform(geometry=forearm, translation=elbow.origin, rotation=elbow.rotation)

    axle = m.rotate(geometry=m.cylinder(radius=0.115, height=0.23, segments=32), angle=1.5707963267948966, axis=(1, 0, 0))
    shoulder_joint = m.translate(geometry=axle, offset=shoulder.origin)
    elbow_joint = m.translate(geometry=axle, offset=elbow.origin)
    wrist_location = m.transform_point(point=vector(0, 0, upper_length), translation=elbow.origin, rotation=elbow.rotation)
    wrist = m.translate(geometry=m.sphere(radius=0.085, segments=32, rings=16), offset=wrist_location)

    palm = m.translate(geometry=m.box(width=jaw_gap + 0.11, depth=0.13, height=0.10), offset=vector(0, 0, 0.041))
    finger = m.translate(geometry=m.box(width=0.045, depth=0.10, height=0.15), offset=vector(jaw_gap * 0.5 + 0.0225, 0, 0.147))
    gripper = join([palm, finger, m.mirror(geometry=finger)])
    gripper = m.transform(geometry=gripper, translation=wrist_location, rotation=elbow.rotation)

    arm = join([pedestal, shoulder_joint, elbow_joint, link, forearm, wrist, gripper])

    return join([base, m.rotate(geometry=arm, angle=base_angle)])

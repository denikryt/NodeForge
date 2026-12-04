from packages import modeling as m
from packages import nodes

def bench_vise(
        opening: Float["Jaw Opening"] = 0.62,
        width: Float["Jaw Width"] = 0.85,
        jaw_height: Float["Jaw Height"] = 0.52,
        travel: Float["Handle Angle"] = 0.35
        ) -> Geometry:

    # Simplified assembly; guides overlap housings.
    base = m.fillet(geometry=m.box(width=2.2, depth=width + 0.25, height=0.22), radius=0.035)
    fixed = m.attach(geometry=m.box(width=0.25, depth=width, height=jaw_height), target=base, source_anchor="bottom_left", target_anchor="top_left", offset=vector(0.13, 0, -0.015))
    movable = m.translate(geometry=fixed, offset=vector(opening + 0.25, 0, 0))
    rail = m.attach(geometry=m.box(width=1.70, depth=0.30, height=0.14), target=base, offset=vector(0.08, 0, 0.045))
    screw = m.rotate(geometry=m.cylinder(radius=0.065, height=1.25, segments=48), angle=1.57079632679, axis=(0, 1, 0))
    screw = m.translate(geometry=screw, offset=vector(opening - 0.15, 0, 0.35))
    knob = m.rotate(geometry=m.cylinder(radius=0.105, height=0.17, segments=48), angle=1.57079632679, axis=(0, 1, 0))
    knob = m.translate(geometry=knob, offset=vector(opening + 0.52, 0, 0.35))
    # The crossbar turns about the screw axis (X), not the vertical axis.
    bar = m.rotate(geometry=m.cylinder(radius=0.027, height=0.72, segments=32), angle=travel - 1.57079632679, axis=(1, 0, 0))
    bar = m.translate(geometry=bar, offset=vector(opening + 0.54, 0, 0.35))

    return join([base, fixed, movable, rail, screw, knob, bar])

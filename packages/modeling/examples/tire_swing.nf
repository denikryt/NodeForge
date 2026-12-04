from packages import modeling as m
from packages import math

def tire_swing(
        beam_span: Float["Beam Length"] = 2.1,
        stand_height: Float["Stand Height"] = 1.9,
        spread: Float["Leg Spread"] = 1.0,
        tire_radius: Float["Tire Radius"] = 0.32,
        rope_span: Float["Rope Length"] = 1.12,
        swing_angle: Float["Swing Angle (rad)"] = 0.15
        ) -> Geometry:

    leg_span = math.sqrt(stand_height * stand_height + spread * spread * 0.25)
    tilt = math.atan2(spread * 0.5, stand_height)
    leg = m.rotate(geometry=m.cylinder(radius=0.045, height=leg_span, segments=24), angle=tilt, axis=(1, 0, 0))
    leg = m.translate(geometry=leg, offset=vector(-beam_span * 0.44, spread * 0.25, stand_height * 0.5))
    legs = join([leg, m.mirror(geometry=leg, normal=(0, 1, 0))])
    legs = join([legs, m.mirror(geometry=legs)])
    beam = m.rotate(geometry=m.cylinder(radius=0.052, height=beam_span, segments=32), angle=1.57079632679, axis=(0, 1, 0))
    beam = m.translate(geometry=beam, offset=vector(0, 0, stand_height))

    tire_section = m.translate(geometry=m.ellipse(width=tire_radius * 0.43, height=tire_radius * 0.32, segments=32), offset=vector(tire_radius, 0, 0))
    tire = m.revolve(profile=tire_section, segments=96, __inline__=False, profile_mode="CONTOUR")
    tire = m.translate(geometry=tire, offset=vector(0, 0, stand_height - rope_span))
    rope_top = vector(0, 0, stand_height - 0.045)
    rope_bottom = vector(tire_radius, 0, stand_height - rope_span + tire_radius * 0.14)
    direction = rope_top - rope_bottom
    rope = m.transform(geometry=m.cylinder(radius=0.012, height=math.length(direction), segments=16), translation=(rope_top + rope_bottom) * 0.5, rotation=m.orient(direction=direction))
    ropes = m.circular_pattern(geometry=rope, count=3, radius=0.0, realize=True)
    moving = m.rotate(geometry=join([tire, ropes]), angle=swing_angle, axis=(1, 0, 0), pivot=vector(0, 0, stand_height))

    return join([legs, beam, moving])

from packages import modeling as m
from packages import math

def ironing_board(
        board_span: Float["Board Length"] = 1.25,
        board_width: Float["Board Width"] = 0.39,
        board_height: Float["Board Height"] = 0.85,
        foot_span: Float["Foot Spread"] = 0.86
        ) -> Geometry:

    profile = m.rounded_rectangle(width=board_span, height=board_width, radius=board_width * 0.44, segments=12)
    board = m.extrude(profile=profile, height=0.026, profile_mode="CONTOUR")
    board = m.translate(geometry=board, offset=vector(0, 0, board_height))

    leg_span = math.sqrt(board_height * board_height + foot_span * foot_span)
    tilt = math.atan2(foot_span, board_height)
    leg = m.rotate(geometry=m.cylinder(radius=0.016, height=leg_span, segments=24), angle=tilt, axis=(0, 1, 0))
    leg = m.translate(geometry=leg, offset=vector(0, -board_width * 0.29, board_height * 0.5))
    pair = join([leg, m.mirror(geometry=leg, normal=(0, 1, 0))])
    other = m.rotate(geometry=m.cylinder(radius=0.016, height=leg_span, segments=24), angle=-tilt, axis=(0, 1, 0))
    other = m.translate(geometry=other, offset=vector(0, -board_width * 0.19, board_height * 0.5))
    second_pair = join([other, m.mirror(geometry=other, normal=(0, 1, 0))])
    foot = m.rotate(geometry=m.cylinder(radius=0.021, height=board_width * 0.94, segments=24), angle=1.57079632679, axis=(1, 0, 0))
    foot = m.translate(geometry=foot, offset=vector(-foot_span * 0.5, 0, 0))
    axle = m.rotate(geometry=m.cylinder(radius=0.013, height=board_width * 0.67, segments=24), angle=1.57079632679, axis=(1, 0, 0))
    axle = m.translate(geometry=axle, offset=vector(0, 0, board_height * 0.5))

    return join([board, pair, second_pair, foot, m.mirror(geometry=foot), axle])

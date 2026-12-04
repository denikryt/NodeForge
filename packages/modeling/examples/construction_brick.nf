from packages import modeling as m
from packages import math

# Based on CadQuery: Lego Brick (2 x 6 by default).
def construction_brick(
        columns: Int["Columns"] = 6,
        rows: Int["Rows"] = 2,
        brick_height: Float["Brick Height"] = 9.6,
        pitch: Float["Stud Pitch"] = 8.0,
        clearance: Float["Side Clearance"] = 0.1,
        stud_d: Float["Stud Diameter"] = 4.8,
        stud_h: Float["Stud Height"] = 1.8
        ) -> Geometry:

    wall = (pitch - 2 * clearance - stud_d) * 0.5
    outer = m.box(width=columns * pitch - 2 * clearance,
                  depth=rows * pitch - 2 * clearance, height=brick_height)
    body = m.shell(geometry=outer, thickness=wall, open_faces=position().z < -brick_height * 0.49,
                   __inline__=False)

    stud = m.cylinder(radius=stud_d * 0.5, height=stud_h + wall * 0.5, segments=48)
    stud = m.translate(geometry=stud, offset=vector(0, 0, brick_height * 0.5 + (stud_h - wall * 0.5) * 0.5))
    studs = m.rectangular_pattern(geometry=stud, columns=columns, rows=rows, spacing_x=pitch, spacing_y=pitch, realize=True)
    body = m.union(a=body, b=studs)

    post_h = brick_height - wall * 0.5
    tube = m.tube(outer_radius=(pitch - wall) * 0.5, inner_radius=stud_d * 0.5, height=post_h, segments=48)
    tube = m.translate(geometry=tube, offset=vector(0, 0, -wall * 0.25))
    tubes = m.rectangular_pattern(geometry=tube, columns=columns - 1, rows=rows - 1, spacing_x=pitch, spacing_y=pitch, realize=True)
    rod = m.cylinder(radius=wall, height=post_h, segments=48)
    rod = m.translate(geometry=rod, offset=vector(0, 0, -wall * 0.25))
    row_posts = m.rectangular_pattern(geometry=rod, columns=columns - 1, rows=math.select(rows == 1, 1, 0),
                                      spacing_x=pitch, spacing_y=pitch, realize=True)
    col_posts = m.rectangular_pattern(geometry=rod, columns=math.select(columns == 1, 1, 0), rows=rows - 1,
                                      spacing_x=pitch, spacing_y=pitch, realize=True)

    return m.union(a=body, b=join([tubes, row_posts, col_posts]))

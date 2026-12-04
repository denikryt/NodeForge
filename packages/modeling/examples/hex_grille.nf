from packages import modeling as m
from packages import nodes

def hex_grille(
        columns: Int["Columns"] = 5,
        rows: Int["Rows"] = 4,
        hole_radius: Float["Hole Radius"] = 0.105,
        spacing: Float["Spacing"] = 0.37,
        thickness: Float["Thickness"] = 0.10
        ) -> Geometry:

    w = columns * spacing + 0.25
    d = rows * spacing + 0.12
    plate = m.translate(geometry=m.extrude(profile=m.rounded_rectangle(width=w, height=d, radius=0.08), height=thickness, __inline__=False, profile_mode="CONTOUR"), offset=vector(0, 0, -thickness / 2))
    cutter = m.cylinder(radius=hole_radius, height=thickness * 3, segments=6)
    first = m.rectangular_pattern(geometry=cutter, columns=columns, rows=rows, spacing_x=spacing, spacing_y=spacing, realize=True)
    second = m.rectangular_pattern(geometry=cutter, columns=columns - 1, rows=rows - 1, spacing_x=spacing, spacing_y=spacing, realize=True)

    return m.difference(a=plate, b=join([first, second]), solver="EXACT")

from packages import modeling as m
from packages import math

def corrugated_panel(
        width: Float["Width"] = 96.0,
        panel_length: Float["Length"] = 180.0,
        wave_height: Float["Wave Height"] = 3.2,
        waves: Int["Wave Count"] = 6,
        thickness: Float["Sheet Thickness"] = 0.15,
        samples: Int["Samples Across"] = 145
        ) -> Geometry:

    p = position()
    angle = p.x * waves * 6.283185307179586
    surface = m.parametric_surface(count_u=samples, count_v=2,
        position=vector((p.x - 0.5) * width, (p.y - 0.5) * panel_length,
               wave_height * 0.5 * math.cos(angle)))

    return m.solidify(geometry=surface, thickness=thickness, __inline__=False)

from packages import modeling as m

def loft_handle(
        rect_w: Float["Rectangle Width"] = 0.8,
        rect_h: Float["Rectangle Height"] = 1.2,
        ellipse_w: Float["Ellipse Width"] = 3.0,
        ellipse_h: Float["Ellipse Height"] = 2.0,
        span: Float["Length"] = 7.0
        ) -> Geometry:

    # Sand3D CAD row c4ecfaff: rectangle to ellipse loft.
    start = m.rectangle(width=rect_w, height=rect_h)
    finish = m.ellipse(width=ellipse_w, height=ellipse_h, segments=64)
    finish = m.translate(geometry=finish, offset=vector(0, 0, span))

    return m.loft(sections=[start, finish], segments=24, __inline__=False, profile_mode="CONTOUR", weld_distance=0.0001)

from packages import modeling as m

def drawer_divider_grid(
        width: Float["Width"] = 12.0,
        depth: Float["Depth"] = 9.0,
        height: Float["Height"] = 3.0,
        wall: Float["Wall Thickness"] = 0.3,
        columns: Int["Columns"] = 4,
        rows: Int["Rows"] = 3
        ) -> Geometry:

    span_x = width - wall
    span_y = depth - wall
    dx = span_x / columns
    dy = span_y / rows

    frame = m.rectangle(width=span_x, height=span_y)
    x = -span_x * 0.5 + dx
    y = -span_y * 0.5 + dy
    vertical = m.polyline(points=[vector(x, -span_y * 0.5, 0), vector(x, span_y * 0.5, 0)])
    horizontal = m.polyline(points=[vector(-span_x * 0.5, y, 0), vector(span_x * 0.5, y, 0)])
    verticals = m.linear_pattern(geometry=vertical, count=columns - 1, offset=vector(dx, 0, 0), realize=True)
    horizontals = m.linear_pattern(geometry=horizontal, count=rows - 1, offset=vector(0, dy, 0), realize=True)

    profile = m.stroke(path=join([frame, verticals, horizontals]), width=wall,
        join="MITER", cap="SQUARE", __inline__=False)

    return m.extrude(profile=profile, height=height, profile_mode="REGION", __inline__=False)

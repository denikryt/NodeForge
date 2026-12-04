from packages import modeling as m

def gate(
        width: Float["Leaf Width"] = 0.75,
        height: Float["Leaf Height"] = 1.2,
        post: Float["Post Width"] = 0.1,
        left_angle: Float["Left Angle (rad)"] = 1.0471975512,
        right_angle: Float["Right Angle (rad)"] = 0.0
        ) -> Geometry:

    column = m.box(width=post, depth=post, height=height + 0.3)
    column = m.translate(geometry=column, offset=vector(-width - post * 0.5, 0, (height + 0.3) * 0.5))
    leaf_thickness = 0.04
    board = m.box(width=width, depth=leaf_thickness, height=height)
    board = m.translate(geometry=board, offset=vector(-width * 0.5, 0, 0.15 + height * 0.5))
    handle = m.rotate(geometry=m.cylinder(radius=0.01, height=0.06), angle=-1.57079632679, axis=vector(1, 0, 0))
    handle = m.translate(geometry=handle, offset=vector(-0.06, 0.05, 0.15 + height * 0.5))
    leaf = join([board, handle])
    # Hinge at the front outer corner; the leaf clears the post when opening.
    hinge = vector(-width, leaf_thickness * 0.5, 0)
    left = m.rotate(geometry=leaf, angle=left_angle, axis=(0, 0, 1), pivot=hinge)
    right = m.mirror(geometry=m.rotate(geometry=leaf, angle=right_angle, axis=(0, 0, 1), pivot=hinge))

    return join([column, m.mirror(geometry=column), left, right])

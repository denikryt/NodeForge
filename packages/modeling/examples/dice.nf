from packages import modeling as m

def dice(
        size: Float["Size"] = 2.4,
        rounding: Float["Corner Radius"] = 0.26,
        pip_radius: Float["Pip Radius"] = 0.18
        ) -> Geometry:

    body = m.fillet(geometry=m.cube(size=size), radius=rounding, segments=5)
    step = size * 0.245
    pip = m.translate(geometry=m.sphere(radius=pip_radius, segments=24, rings=12), offset=vector(0, 0, size * 0.5 + pip_radius * 0.2))
    diagonal = m.translate(geometry=pip, offset=vector(step, step, 0))
    pair = join([diagonal, m.rotate(geometry=diagonal, angle=3.141592653589793)])
    triple = join([pair, pip])
    corners = m.rectangular_pattern(geometry=pip, columns=2, rows=2, spacing_x=step * 2, spacing_y=step * 2, realize=True)
    five = join([corners, pip])
    six = m.rectangular_pattern(geometry=pip, columns=2, rows=3, spacing_x=step * 2, spacing_y=step, realize=True)

    cutters = join([pip, m.rotate(geometry=six, angle=3.141592653589793, axis=(1, 0, 0)),
                    m.rotate(geometry=pair, angle=-1.5707963267948966, axis=(1, 0, 0)),
                    m.rotate(geometry=five, angle=1.5707963267948966, axis=(1, 0, 0)),
                    m.rotate(geometry=triple, angle=1.5707963267948966, axis=(0, 1, 0)),
                    m.rotate(geometry=corners, angle=-1.5707963267948966, axis=(0, 1, 0))])

    return m.difference(a=body, b=cutters)

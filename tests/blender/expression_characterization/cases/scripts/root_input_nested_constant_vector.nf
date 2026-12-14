def inner(g: Geometry, v: Vector, __inline__=True):
    return g

def outer(g: Geometry, x: Float = 2.0, __inline__=True):
    return inner(g, vector(x, 0, 0))

output(outer(input(Geometry)))

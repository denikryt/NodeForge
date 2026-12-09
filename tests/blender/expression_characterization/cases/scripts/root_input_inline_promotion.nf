def move(g: Geometry, delta: Float["Distance"] = 2.0, __inline__=True):
    return transform(g, translation=vector(delta, 0, 0))

output(move(input(Geometry), **input()))

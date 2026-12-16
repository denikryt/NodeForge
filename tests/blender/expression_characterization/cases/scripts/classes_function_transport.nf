class Shape:
    width: Float

def identity(shape: Shape) -> Shape:
    return shape

shape=Shape(2.0)
copy=identity(shape)
output(point(vector(copy.width,0,0)))

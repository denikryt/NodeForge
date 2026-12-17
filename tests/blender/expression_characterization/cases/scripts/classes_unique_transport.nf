class Shape:
    width: Float
def identity(shape: Shape) -> Shape:
    return shape
a=identity(Shape(2.0), __unique__=True)
b=a.width

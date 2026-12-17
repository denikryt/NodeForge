class Shape:
    width: Float
class Other:
    width: Float
def identity(shape: Shape) -> Shape:
    return shape
shape=identity(Other(2.0))

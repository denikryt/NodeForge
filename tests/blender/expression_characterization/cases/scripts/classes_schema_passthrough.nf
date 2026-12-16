class Shape:
    width: Float
class Leaf:
    shape: Shape
def identity(leaf: Leaf) -> Leaf:
    return leaf
a=identity(Leaf(Shape(2.0)))
v=a.shape.width

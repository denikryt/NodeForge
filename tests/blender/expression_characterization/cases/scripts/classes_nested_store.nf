class Shape:
    width: Float
class Leaf:
    shape: Shape
leaf=Leaf(Shape(1.0))
old=leaf
leaf.shape.width=2.0
leaf.shape=Shape(3.0)
a=old.shape.width
b=leaf.shape.width

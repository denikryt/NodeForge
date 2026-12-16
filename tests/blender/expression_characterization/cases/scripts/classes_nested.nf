class Shape:
    width: Float
class Leaf:
    shape: Shape
leaf = Leaf(Shape(2.0))
alias = leaf
a = leaf.shape.width
b = alias.shape.width

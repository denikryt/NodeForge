class Shape:
    width: Float
    def measured(self) -> Float:
        return self.width
class Leaf:
    shape: Shape
    def measured(self) -> Float:
        return self.shape.measured()
leaf=Leaf(Shape(1.0))
alias=leaf
a=leaf.shape.measured()
b=alias.measured()

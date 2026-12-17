class Shape:
    width: Float
    def blend(self, other: Shape) -> Shape:
        return other
class Other:
    width: Float
a=Shape(1.0).blend(Other(2.0))

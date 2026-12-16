class Shape:
    width: Float
class Other:
    width: Float
class Container:
    shape: Shape
a = Container(Other(2.0))

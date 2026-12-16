class Dimensions:
    width: Float
    height: Float = 2.0
    depth: Int = 3
first = Dimensions(1.0)
second = Dimensions(width=4.0, height=5.0)
a = first.width
b = first.height
c = second.height

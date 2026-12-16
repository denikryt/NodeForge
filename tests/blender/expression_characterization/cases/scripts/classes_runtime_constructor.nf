class Dimensions:
    width: Float
    height: Float = 2.0
    depth: Int = 3
w = input(5.0)
d = Dimensions(w)
output(point(vector(d.width, d.height, d.depth)))

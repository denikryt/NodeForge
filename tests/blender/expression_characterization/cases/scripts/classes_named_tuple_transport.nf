class Shape:
    width: Float
def pair(shape: Shape):
    return (shape, shape.width)
def named(shape: Shape):
    return {"shape": shape, "width": shape.width}
a,b=pair(Shape(2.0))
r=named(a)
v=r.shape.width
w=r.width

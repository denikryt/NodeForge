class Shape:
    width: Float
def interpolate(a: Shape,b: Shape,factor: Float) -> Shape:
    return Shape(a.width + (b.width-a.width)*factor)
shape=interpolate(Shape(1.0),Shape(3.0),0.5)
a=shape.width

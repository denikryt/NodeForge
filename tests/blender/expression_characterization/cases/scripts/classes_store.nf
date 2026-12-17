class Shape:
    width: Float
    height: Float = 2.0
shape=Shape(1.0)
old=shape
before=shape.width
shape.width=3
a=old.width
b=shape.width

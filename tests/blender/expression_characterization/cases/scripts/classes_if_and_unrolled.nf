class Shape:
    width: Float
    height: Float
enabled=input(True)
if enabled:
    shape=Shape(2.0,3.0)
else:
    shape=Shape(5.0,7.0)
selected=shape if enabled else Shape(11.0,13.0)
for i in range(3):
    selected=Shape(selected.width+1.0,selected.height)
output(point(vector(shape.width,selected.width,selected.height)))

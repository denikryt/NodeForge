class Shape:
    width: Float

    def append(self, amount: Float = 1.0) -> Shape:
        return Shape(self.width + amount)

    def add(self, amount: Float) -> Shape:
        return Shape(self.width + amount)

    def extend(self, amount: Float) -> Shape:
        return Shape(self.width + amount)

    def info(self, y: Float) -> Geometry:
        return point(vector(self.width, y, 0))

shape = Shape(2.0)
shape.append(amount=3.0)
Shape(8.0).append()
total = 0.0
for i in repeat_range(2):
    shape.add(5.0)
    shape.extend(3.0)
    total = total + 1.0
output(shape.info(total))

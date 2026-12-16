class Leaf:
    width: Float
    length: Float
    def interpolate(self, other: Leaf, factor: Float) -> Leaf:
        width = self.width + (other.width - self.width) * factor
        leaf_length = self.length + (other.length - self.length) * factor
        return Leaf(width, leaf_length)
    def mesh(self) -> Geometry:
        return transform(cube(1.0), scale=vector(self.width, self.length, 0.1))

def plant(start: Leaf, end: Leaf, count: Int) -> Geometry:
    geometry = empty_geometry()
    for i in range(count):
        factor = i / (count - 1 if count > 1 else 1)
        leaf = start.interpolate(end, factor)
        piece = transform(leaf.mesh(), translation=vector(i * 10, 0, 0))
        geometry = join(geometry, piece)
    return geometry

count = input(3)
output(plant(Leaf(1.0, 2.0), Leaf(3.0, 6.0), count))

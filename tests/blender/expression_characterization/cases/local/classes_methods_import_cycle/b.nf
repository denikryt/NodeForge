from local import a
class Leaf:
    shape: a.Shape
    def measured(self) -> Float:
        return self.shape.width

from local import b
class Shape:
    width: Float
    def make_leaf(self) -> b.Leaf:
        return b.Leaf(self)

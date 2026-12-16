class Shape:
    width: Float
    def measured(self) -> Float:
        return self.width
shape=Shape(2.0)
a=shape.measured(__inline__=True)
b=shape.measured(__unique__=True)
c=shape.measured(__unique__=True)

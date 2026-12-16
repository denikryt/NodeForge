class Shape:
    width: Float
    def changed(self, width: Float) -> Shape:
        self.width = width
        return self
shape=Shape(1.0)
changed=shape.changed(2.0)
a=shape.width
b=changed.width

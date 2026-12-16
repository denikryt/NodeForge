class Segment:
    start: Vector
    end: Vector
    def translated(self, offset: Vector) -> Segment:
        return Segment(self.start + offset, self.end + offset)
    def point(self, factor: Float) -> Vector:
        return self.start + (self.end - self.start) * factor
segment=Segment(vector(0,0,0),vector(2,0,0))
moved=segment.translated(vector(1,0,0))
a=moved.point(0.5)
b=segment.point(0.5)
output(point(a))

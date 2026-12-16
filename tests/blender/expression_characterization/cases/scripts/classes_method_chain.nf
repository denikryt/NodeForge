class Segment:
    start: Vector
    end: Vector
    def translated(self, offset: Vector) -> Segment:
        return Segment(self.start + offset, self.end + offset)
    def point(self, factor: Float) -> Vector:
        return self.start + (self.end - self.start) * factor
center=Segment(vector(0,0,0),vector(2,0,0)).translated(vector(1,0,0)).point(0.5)
output(point(center))

class Segment:
    start: Vector
    end: Vector
    radius: Float = 0.1

    def point(self, t: Float) -> Vector:
        return self.start + (self.end - self.start) * t

    def translated(self, offset: Vector) -> Segment:
        return Segment(self.start + offset, self.end + offset, self.radius)

segment = Segment(vector(0, 0, 0), vector(0, 0, 2))
moved = segment.translated(vector(1, 0, 0))
center = moved.point(0.5)
output(point(center))

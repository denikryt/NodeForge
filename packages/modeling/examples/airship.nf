from packages import modeling as m

def airship(
        span: Float["Envelope Length"] = 2.8,
        radius: Float["Envelope Radius"] = 0.42,
        fin_size: Float["Fin Size"] = 0.28,
        cabin_span: Float["Cabin Length"] = 0.65
        ) -> Geometry:

    hull = m.scale(geometry=m.sphere(radius=1.0, segments=96, rings=48), factor=vector(radius, radius, span * 0.5))
    fin_profile = m.polygon(points=[
        vector(radius * 0.40, -span * 0.42, 0),
        vector(radius + fin_size, -span * 0.43, 0),
        vector(radius + fin_size * 0.8, -span * 0.28, 0),
        vector(radius * 0.58, -span * 0.19, 0),
        vector(radius * 0.24, -span * 0.28, 0)
    ])
    fin = m.extrude(profile=fin_profile, height=radius * 0.07, profile_mode="CONTOUR")
    fin = m.translate(geometry=fin, offset=vector(0, 0, -radius * 0.035))
    fin = m.rotate(geometry=fin, angle=1.57079632679, axis=(1, 0, 0))
    fins = m.circular_pattern(geometry=fin, count=4, radius=0.0, realize=True)
    hull = m.union(a=hull, b=fins)
    hull = m.rotate(geometry=hull, angle=1.57079632679, axis=(0, 1, 0))

    cabin = m.scale(geometry=m.sphere(radius=1.0, segments=48, rings=24), factor=vector(cabin_span * 0.5, radius * 0.38, radius * 0.25))
    cabin = m.translate(geometry=cabin, offset=vector(span * 0.09, 0, -radius * 1.10))

    return join([hull, cabin])

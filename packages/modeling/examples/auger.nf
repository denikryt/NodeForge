from packages import modeling as m
from packages import nodes

def auger(
        turns: Int["Turns"] = 3,
        pitch: Float["Pitch"] = 5.0,
        core_radius: Float["Core Radius"] = 1.7,
        flight_radius: Float["Flight Radius"] = 5.6,
        flight_width: Float["Flight Width"] = 0.8
        ) -> Geometry:

    # Helically twisted radial strip, horizontal cross section.
    h = turns * pitch
    section = m.polygon(points=[
        vector(core_radius * 0.83, -flight_width / 2, 0), 
        vector(flight_radius, -flight_width / 2, 0), 
        vector(flight_radius, flight_width / 2, 0), 
        vector(core_radius * 0.83, flight_width / 2, 0)
        ])
    
    flight = m.extrude(profile=section, height=h, twist=turns * 6.283185307179586, segments=turns * 64, __inline__=False, profile_mode="CONTOUR", weld_distance=0.00001)
    core = m.translate(geometry=m.cylinder(radius=core_radius, height=h + 1.6, segments=64), offset=vector(0, 0, h / 2))

    return m.union(a=core, b=flight, solver="EXACT")

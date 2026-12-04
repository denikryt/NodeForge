from packages import modeling as m
from packages import math
from packages import nodes

def bus_shelter(
        span: Float["Shelter Width"] = 3.6,
        depth: Float["Shelter Depth"] = 1.55,
        height: Float["Eave Height"] = 2.2,
        rise: Float["Roof Rise"] = 0.38,
        roof_samples: Int["Roof Samples"] = 32
        ) -> Geometry:

    p = position()
    x = (p.x - 0.5) * span
    y = (p.y - 0.5) * depth
    z = height + rise * math.sin(p.y * 3.141592653589793)
    skin = m.parametric_surface(count_u=13, count_v=roof_samples, position=vector(x, y, z))
    bottom = nodes.flip_faces(mesh=skin)
    raised = nodes.extrude_mesh(mesh=skin, offset_scale=0.045,
                                 individual=False).mesh
    roof = nodes.merge_by_distance(geometry=join([raised, bottom]), distance=0.00001)

    beam = m.box(width=span - 0.04, depth=0.075, height=0.09)
    beam = m.align(geometry=beam, target=roof, source_anchor="top", target_anchor="bottom", axes="Z", offset=vector(0, 0, 0.012))
    beam = m.translate(geometry=beam, offset=vector(0, depth * 0.5 - 0.035, 0))
    beams = join([beam, m.mirror(geometry=beam, normal=(0, 1, 0))])

    base_z = m.anchor(geometry=beam, name="bottom").z
    post = m.translate(geometry=m.box(width=0.08, depth=0.08, height=base_z + 0.04), offset=vector(0, 0, base_z * 0.5))
    posts = m.rectangular_pattern(geometry=post, columns=2, rows=2, spacing_x=span - 0.22,
                                  spacing_y=depth - 0.07, realize=True)

    back = m.box(width=span - 0.27, depth=0.035, height=height - 0.34)
    back = m.translate(geometry=back, offset=vector(0, depth * 0.5 - 0.035, height * 0.5))
    bench = m.translate(geometry=m.box(width=span * 0.78, depth=0.34, height=0.07), offset=vector(0, depth * 0.26, 0.48))
    leg = m.translate(geometry=m.box(width=0.07, depth=0.29, height=0.48), offset=vector(0, depth * 0.26, 0.24))
    legs = m.linear_pattern(geometry=leg, count=3, offset=vector(span * 0.32, 0, 0), realize=True)
    legs = m.translate(geometry=legs, offset=vector(-span * 0.32, 0, 0))

    return join([roof, beams, posts, back, bench, legs])

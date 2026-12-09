g = input(Geometry)
other = node("NodeGroupInput", output="Geometry", typ=Geometry)
output({"Incoming": g, "Again": input(Geometry), "Raw": other})

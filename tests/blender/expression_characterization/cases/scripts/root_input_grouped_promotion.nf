def shape(size: Float["Size"] = 2.0, height: Float["Height"] = 1.0, count: Int = 3):
    return transform(cube(size), translation=vector(0, 0, height))

output(shape(size=input(4.0, name="Width"), **input()))

SIZE = 2.5

def shape(size: Float["Size"] = SIZE):
    return cube(size)

ignored = input(99.0)
output(shape(ignored))

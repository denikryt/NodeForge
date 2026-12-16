class Dimensions:
    width: Float
    height: Float
class Leaf:
    dimensions: Dimensions
count=input(3)
leaf=Leaf(Dimensions(1.0,2.0))
alias=leaf
before=leaf.dimensions.width
for i in repeat_range(count):
    if i > 0:
        leaf.dimensions.width=leaf.dimensions.width+2.0
    else:
        leaf.dimensions.width=leaf.dimensions.width+1.0
    leaf=Leaf(Dimensions(leaf.dimensions.width,leaf.dimensions.height+1.0))
output(point(vector(before,leaf.dimensions.width,leaf.dimensions.height+alias.dimensions.height)))

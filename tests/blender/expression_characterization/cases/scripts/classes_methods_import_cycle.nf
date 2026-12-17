from local.a import Shape as S
from local import a
x=S(1.0)
y=a.Shape(2.0)
first=x.make_leaf()
second=y.make_leaf()
v=first.measured()
w=second.measured()

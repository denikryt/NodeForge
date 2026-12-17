# Classes

A class defines a type with named, typed fields and optional methods.

## Declare and create an instance

Declare a class at the top level of a `.nf` module. Write each field as `name: Type`. Fields can use [built-in types](SYNTAX.md#runtime-types) or other classes.

```python
class Size:
    width: Float
    height: Float = 1.0

width = input(2.0)
size = Size(width)
other = Size(height=3.0, width=4.0)
value = size.height
```

Positional arguments follow field order. Keyword arguments use the field names and can appear in any order. A field without a default requires an argument. Field defaults use compile-time values from the defining module, as [function defaults](WRITING_FUNCTIONS.md#parameters-and-sockets) do. A field typed as another class requires an instance of that class.

A class must have at least one field. Field and method names must be unique within the class. `Type` is reserved as a field name. Fields can refer to classes declared later in the module. Recursive fields, including cycles through other classes, are unsupported. Class bodies support typed fields and instance methods. Inheritance, decorators, and special methods such as `__init__` are unsupported.

## Read and change fields

Use dots to read and assign fields, including fields of a nested instance.

```python
class Part:
    size: Size

part = Part(Size(2.0))
previous = part
part.size.width = 4.0
part.size = Size(6.0)

old_width = previous.size.width
new_width = part.size.width
```

Each assignment updates the variable at the start of the path. Here `previous.size.width` stays at `2.0`. A field assignment starts from an existing variable and supplies a value of the field's type. A field of type `Float` also accepts `Int`.

## Write and call methods

A method starts with an unannotated `self` parameter. In a call such as `tile.widen(2.0)`, `tile` supplies `self`. The other parameters and return values follow the [function rules](WRITING_FUNCTIONS.md).

```python
class Tile:
    width: Float

    def widen(self, amount: Float) -> Tile:
        self.width = self.width + amount
        return self

    def measure(self) -> Float:
        return self.width

tile = Tile(2.0)
wider = tile.widen(1.0).widen(amount=2.0)
width = wider.measure()
```

The original `tile.width` is still `2.0`. Return the updated instance and assign it back, for example `tile = tile.widen(1.0)`, to keep the change. You can also call a method on a nested field, a constructor result, or the result of another method. Methods support [inline compilation](SYNTAX.md#inline-compilation) and [unique groups](SYNTAX.md#shared-and-unique-groups). A grouped method has a **Self** input.

## Pass instances through functions

Use a class name in parameter and return annotations. A class parameter requires an instance and cannot have a default. The usual socket label syntax also works with class annotations. In Blender, each class input or output appears as one Bundle socket.

```python
def keep(size: Size["Input Size"]) -> Size["Output Size"]:
    return size

def measure(size: Size):
    return size, size.width

def describe(size: Size):
    return {"size": size, "width": size.width}

saved = keep(Size(2.0))
value, width = measure(saved)
result = describe(value)
height = result.size.height
```

A class is identified by its declaration. Two classes with the same fields are still different types. Pass a field to a built-in, raw node, or Python extension when it needs a value of that field's type. Instances themselves are supported by `.nf` functions and methods. Top-level `input()` and `output()`, native `Bundle` parameters, and arrays do not accept class instances.

## Use instances in branches and loops

When a runtime branch selects between instances, both branches must produce instances of the same class. A value carried through a Repeat Zone keeps its class. You can assign a whole instance or update a field.

```python
enabled = input(True)
count = input(3)
size = Size(2.0) if enabled else Size(4.0)
if enabled:
    size.height = 2.0
else:
    size.height = 3.0

for i in range(2):
    size.width = size.width + 0.5

for i in repeat_range(count):
    size.width = size.width + 1.0

output(cube(size.width + size.height))
```

The same type rule applies to runtime `if` statements. Compile-time loops can create and update instances as well. See [If Statements](SYNTAX.md#if-statements) and [For Statements](SYNTAX.md#for-statements).

## Import classes

If `dimensions.nf` in Local declares `Size`, import the class directly or through its module. Both forms refer to the same type.

```python
from local.dimensions import Size as PartSize
from local import dimensions

first = PartSize(2.0)
second = dimensions.Size(4.0)
```

Examples use the same import forms with `examples`. For a package named `shapes` with `functions/dimensions.nf`, the qualified class name is `shapes.dimensions.Size` after `from packages import shapes`. Use that name in both calls and annotations. Short package names follow the [package lookup rules](PACKAGES.md#importing-package-callables).

IntelliSense shows constructor arguments, fields, and methods, including on imported classes and chained calls.

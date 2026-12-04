"""Socket-level native Geometry Nodes construction, fields and output finalization."""
import math
from NodeForge.extension_api import ExtensionBackendValue, NFType


class Graph:
    """Small socket-oriented graph builder scoped to one extension invocation."""
    def __init__(self, context):
        self.context = context
        self.group = context.group
        self.created = []
        self.fields = {}

    def create_node(self, kind, inputs=None, **properties):
        """Create a configured Blender node and assign its input sockets."""
        node = self.group.nodes.new(kind)
        self.created.append(node)

        # Properties can change the available sockets, so configure them first.
        for name, value in properties.items():
            setattr(node, name, value)

        for key, value in (inputs or {}).items():
            if isinstance(key, int):
                socket = node.inputs[key]
            else:
                socket = next(
                    socket for socket in node.inputs
                    if socket.enabled and socket.name == key
                )
            self.set_input(socket, value)

        node.location = self.context.location
        return node

    def set_input(self, socket, value):
        """Link a runtime value/socket, assign a constant, or leave None unchanged."""
        if isinstance(value, ExtensionBackendValue):
            value = value.socket

        if hasattr(value, 'is_output'):
            self.group.links.new(value, socket)
        elif value is not None:
            if socket.type == 'BOOLEAN':
                socket.default_value = bool(value)
            else:
                socket.default_value = value

    def create_node_output(self, kind, inputs=None, output=0, **properties):
        """Create a node and return its selected output socket, not the node itself."""
        node = self.create_node(kind, inputs, **properties)

        if isinstance(output, int):
            return node.outputs[output]

        return next(
            socket for socket in node.outputs
            if socket.enabled and socket.name == output
        )

    # Result finalization

    def finalize_result(self, socket, typ=NFType.GEOMETRY):
        """Remove unused nodes, arrange the graph and return one typed NodeForge value."""
        if isinstance(socket, ExtensionBackendValue):
            socket = socket.socket

        self.remove_unused_nodes([socket])
        self.layout_nodes()
        return self.context.value(socket, typ)

    def finalize_results(self, outputs):
        """Finalize one graph for all named outputs, preserving their order and types."""
        sockets = {}
        for name, (socket, typ) in outputs.items():
            if isinstance(socket, ExtensionBackendValue):
                socket = socket.socket
            sockets[name] = (socket, typ)

        self.remove_unused_nodes([socket for socket, _ in sockets.values()])
        self.layout_nodes()

        return {
            name: self.context.value(socket, typ)
            for name, (socket, typ) in sockets.items()
        }

    def remove_unused_nodes(self, outputs):
        """Remove nodes created by this invocation that cannot reach its results."""
        created = set(self.created)
        reachable = set()
        pending = [socket.node for socket in outputs]

        # Walk backwards from the result sockets, following active input links.
        while pending:
            node = pending.pop()
            if node not in created or node in reachable:
                continue
            reachable.add(node)

            for socket in node.inputs:
                if not socket.enabled:
                    continue
                for link in socket.links:
                    if link.is_valid:
                        pending.append(link.from_node)

        for node in self.created[:]:
            if node not in reachable:
                self.created.remove(node)
                self.group.nodes.remove(node)

    def layout_nodes(self):
        """Arrange this invocation's DAG in nonoverlapping columns."""
        created = set(self.created)
        columns = {}

        def column_for(node):
            if node not in columns:
                dependencies = [
                    link.from_node
                    for socket in node.inputs for link in socket.links
                    if link.from_node in created
                ]
                columns[node] = 1 + max(
                    (column_for(dep) for dep in dependencies), default=-1
                )
            return columns[node]

        heights = {}
        x, y = self.context.location
        for node in self.created:
            column = column_for(node)
            row = heights.get(column, 0)
            node.location = (x + column * 240, y - row)

            visible = sum(s.enabled and not s.hide for s in node.inputs)
            visible += sum(s.enabled and not s.hide for s in node.outputs)
            heights[column] = row + 140 + 30 * visible

    # Arithmetic and vector fields

    def math(self, op, a, b=None):
        """Evaluate constant arithmetic when possible; otherwise create a Math node."""
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            operations = {
                'ADD': lambda: a + b,
                'SUBTRACT': lambda: a - b,
                'MULTIPLY': lambda: a * b,
                'DIVIDE': lambda: a / b if b else 0.,
                'MINIMUM': lambda: min(a, b),
                'MAXIMUM': lambda: max(a, b),
                'LESS_THAN': lambda: float(a < b),
                'GREATER_THAN': lambda: float(a > b),
            }
            if op in operations:
                return operations[op]()
        if isinstance(a, (int, float)) and b is None:
            operations = {
                'ABSOLUTE': abs,
                'FLOOR': math.floor,
                'COSINE': math.cos,
                'SINE': math.sin,
                'TANGENT': math.tan,
            }
            if op in operations:
                return operations[op](a)
        if (op in ('ADD', 'SUBTRACT') and b == 0) or (op in ('MULTIPLY', 'DIVIDE') and b == 1):
            return a
        if (op == 'ADD' and a == 0) or (op == 'MULTIPLY' and a == 1):
            return b
        if op == 'MULTIPLY' and (a == 0 or b == 0):
            return 0.
        return self.create_node_output(
            'ShaderNodeMath',
            {0: a, 1: b} if b is not None else {0: a},
            operation=op,
        )

    def integer_math(self, op, a, b):
        """Evaluate constant integer arithmetic or create an Integer Math node."""
        if isinstance(a, int) and isinstance(b, int):
            operations = {
                'ADD': lambda: a + b,
                'SUBTRACT': lambda: a - b,
                'MULTIPLY': lambda: a * b,
                'DIVIDE': lambda: int(a / b) if b else 0,
                'MODULO': lambda: a % b if b else 0,
                'MINIMUM': lambda: min(a, b),
                'MAXIMUM': lambda: max(a, b),
            }
            if op in operations:
                return operations[op]()
        if (op in ('ADD', 'SUBTRACT') and b == 0) or (op in ('MULTIPLY', 'DIVIDE') and b == 1):
            return a
        if (op == 'ADD' and a == 0) or (op == 'MULTIPLY' and a == 1):
            return b
        return self.create_node_output('FunctionNodeIntegerMath', {0: a, 1: b}, operation=op)

    def boolean_math(self, operation, a, b=None):
        """Boolean field combinator."""
        if isinstance(a, (int, float, bool)) and (b is None or isinstance(b, (int, float, bool))):
            if operation == 'NOT':
                return not a
            if operation == 'AND':
                return bool(a and b)
            return bool(a or b)
        return self.create_node_output(
            'FunctionNodeBooleanMath',
            {0: a, 1: b} if b is not None else {0: a},
            operation=operation,
        )

    def compare_integers(self, a, b, operation='EQUAL'):
        """Compare integer topology values without floating-point conversion."""
        return self.create_node_output(
            'FunctionNodeCompare',
            {'A': a, 'B': b},
            data_type='INT',
            operation=operation,
        )

    def vector_math(self, op, a, b=None):
        """Vector math field; SCALE uses a scalar input."""
        if op == 'SCALE' and isinstance(b, (int, float)):
            if b == 1:
                return a
            if b == 0:
                return (0., 0., 0.)
            if isinstance(a, (tuple, list)):
                return tuple(x * b for x in a)
        if op in ('ADD', 'SUBTRACT') and isinstance(b, (tuple, list)) and not any(b):
            return a
        if op == 'ADD' and isinstance(a, (tuple, list)) and not any(a):
            return b
        n = self.create_node('ShaderNodeVectorMath', {0: a}, operation=op)
        if b is not None:
            self.set_input(n.inputs['Scale'] if op == 'SCALE' else n.inputs[1], b)
        return n.outputs['Value' if op in ('DOT_PRODUCT', 'DISTANCE', 'LENGTH') else 'Vector']

    def combine_xyz(self, x=0.0, y=0.0, z=0.0):
        """Combine XYZ values into a constant vector or a Combine XYZ output socket."""
        if all(isinstance(v, (int, float)) for v in (x, y, z)):
            return (x, y, z)
        return self.create_node_output('ShaderNodeCombineXYZ', {'X': x, 'Y': y, 'Z': z})

    def separate_xyz(self, v):
        """Return XYZ components directly for constants, or from a Separate XYZ node."""
        if isinstance(v, (tuple, list)):
            return tuple(v)
        node = self.create_node('ShaderNodeSeparateXYZ', {0: v})
        return tuple(node.outputs)

    # Geometry fields and sampling

    def index_field(self):
        """Current element index field."""
        if 'index' not in self.fields:
            self.fields['index'] = self.create_node_output('GeometryNodeInputIndex')
        return self.fields['index']

    def position_field(self):
        """Current element position field."""
        if 'position' not in self.fields:
            self.fields['position'] = self.create_node_output('GeometryNodeInputPosition')
        return self.fields['position']

    def domain_size(self, geometry, component, output):
        """Uniform count for one geometry component and domain."""
        return self.create_node_output(
            'GeometryNodeAttributeDomainSize',
            {'Geometry': geometry},
            output=output,
            component=component,
        )

    def curve_point_count(self, profile):
        """Number of curve control points."""
        return self.domain_size(profile, 'CURVE', 'Point Count')

    def sample_index(self, geometry, field, index, *, data_type='FLOAT_VECTOR', domain='POINT'):
        """Evaluate an indexed field in the source geometry's domain."""
        return self.create_node_output('GeometryNodeSampleIndex', {'Geometry': geometry, 'Value': field, 'Index': index},
                     data_type=data_type, domain=domain)

    def sample_point_position(self, geometry, index):
        """Sample control-point position by index on source geometry."""
        return self.sample_index(geometry, self.position_field(), index)

    def sample_curve_position(self, geometry, factor):
        """Sample a spline by normalized evaluated arc length."""
        return self.create_node_output(
            'GeometryNodeSampleCurve',
            {'Curves': geometry, 'Factor': factor},
            output='Position',
            data_type='FLOAT',
            mode='FACTOR',
        )

    def capture_attributes(self, geometry, domain, items):
        """Capture fields before changing domains or realizing instances."""
        node = self.create_node('GeometryNodeCaptureAttribute', {'Geometry': geometry}, domain=domain)
        for name, typ, value in items:
            node.capture_items.new(typ, name)
            self.set_input(node.inputs[name], value)
        return node

    # Conditional values

    def switch(self, typ, condition, false=None, true=None):
        """Runtime conditional socket, including empty geometry branches."""
        if isinstance(condition, (bool, int, float)):
            selected = true if condition else false
            if selected is not None:
                return selected
            if typ == 'GEOMETRY':
                return self.join_geometry()
        return self.create_node_output(
            'GeometryNodeSwitch',
            {'Switch': condition, 'False': false, 'True': true},
            input_type=typ,
        )

    def index_switch(self, typ, index, values):
        """Select a runtime value from a compile-time number of entries."""
        if isinstance(index, (int, float)) and int(index) == index and 0 <= index < len(values):
            return values[int(index)]
        n = self.create_node('GeometryNodeIndexSwitch', {'Index': index}, data_type=typ)
        while len(n.index_switch_items) < len(values):
            n.index_switch_items.new()
        while len(n.index_switch_items) > len(values):
            n.index_switch_items.remove(n.index_switch_items[-1])
        for i, v in enumerate(values):
            self.set_input(n.inputs[str(i)], v)
        return next(s for s in n.outputs if s.enabled)

    # Geometry construction and transforms

    def mesh_line(self, count, offset=(1., 0., 0.)):
        """Mesh line used as ordered points."""
        return self.create_node_output('GeometryNodeMeshLine', {'Count': count, 'Offset': offset})

    def mesh_circle(self, count, fill='NONE'):
        """Generate an ordered mesh ring or ngon disk."""
        return self.create_node_output('GeometryNodeMeshCircle', {'Vertices': count}, fill_type=fill)

    def join_geometry(self, *geometries):
        """Concatenate geometry components without Boolean merging."""
        n = self.create_node('GeometryNodeJoinGeometry')
        for g in geometries:
            self.set_input(n.inputs[0], g)
        return n.outputs[0]

    def realize_instances(self, geometry):
        """Materialize instances before mesh-domain operations."""
        return self.create_node_output('GeometryNodeRealizeInstances', {'Geometry': geometry})

    def transform_geometry(self, geometry, translation=None, rotation=None, scale=None):
        """Native component transform, preserving geometry components."""
        translation_identity = translation is None or isinstance(translation, (tuple, list)) and not any(translation)
        scale_identity = scale is None or isinstance(scale, (tuple, list)) and all(x == 1 for x in scale)
        if translation_identity and rotation is None and scale_identity:
            return geometry
        return self.create_node_output(
            'GeometryNodeTransform',
            {'Geometry': geometry, 'Translation': translation, 'Rotation': rotation, 'Scale': scale},
        )

    def axis_angle_rotation(self, axis, angle):
        """Construct axis-angle rotation using native rotation sockets."""
        return self.create_node_output('FunctionNodeAxisAngleToRotation', {'Axis': axis, 'Angle': angle})

    def rotate_vector(self, v, axis, angle):
        """Rotate a vector field about the origin."""
        if isinstance(angle, (float, int)) and angle == 0:
            return v
        return self.create_node_output(
            'FunctionNodeRotateVector',
            {'Vector': v, 'Rotation': self.axis_angle_rotation(axis, angle)},
        )

    def set_position(self, geometry, position):
        """Evaluate a position field on the supplied geometry."""
        # Explicit literals must override the socket's implicit Position field.
        if isinstance(position, (tuple, list)):
            position = self.create_node_output('ShaderNodeCombineXYZ', dict(zip(('X', 'Y', 'Z'), position)))
        return self.create_node_output(
            'GeometryNodeSetPosition',
            {'Geometry': geometry, 'Position': position},
        )

    def flip_faces(self, geometry, selection=True):
        """Reverse selected face winding."""
        if isinstance(selection, (bool, float, int)) and not selection:
            return geometry
        return self.create_node_output('GeometryNodeFlipFaces', {'Mesh': geometry, 'Selection': selection})

    def merge_by_distance(self, geometry, distance):
        """Weld coincident construction vertices."""
        return self.create_node_output(
            'GeometryNodeMergeByDistance',
            {'Geometry': geometry, 'Distance': distance},
        )

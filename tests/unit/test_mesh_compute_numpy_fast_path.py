"""Optimized NumPy buffer normalization must retain validation and ownership."""

from array import array
import math
import pytest

from NodeForge.mesh_compute import MeshInputs, normalize_mesh_result


def test_numpy_fast_float32_path_copies_and_retains_values():
    """C-contiguous coordinates and attributes detach from user callback buffers."""
    np = pytest.importorskip('numpy')
    coords = np.arange(15, dtype=np.float32).reshape(5, 3)
    attrs = np.array([1, 2, 3, 4, 5], dtype=np.float32)
    result = normalize_mesh_result({'positions': coords, 'point_attributes': {'height': attrs}},
                                   vertex_count=5, writes=('height',))
    assert result.positions == array('f', range(15))
    assert result.point_attributes['height'] == array('f', range(1, 6))
    coords[:] = -1
    attrs[:] = -1
    assert result.positions[0] == 0 and result.point_attributes['height'][0] == 1


def test_numpy_strided_and_float64_buffers_supported():
    """Strided and float64 numeric arrays are normalized as detached float32."""
    np = pytest.importorskip('numpy')
    xyz = np.arange(36, dtype=np.float64).reshape(12, 3)[::2]
    attr = np.arange(12, dtype=np.int64)[::2]
    result = normalize_mesh_result({'positions': xyz, 'point_attributes': {'a': attr}},
                                   vertex_count=6, writes=('a',))
    assert list(result.positions) == list(xyz.astype(np.float32).flat)
    assert list(result.point_attributes['a']) == list(attr.astype(np.float32))


@pytest.mark.parametrize('dtype,bad', [
    ('bool', [True, False]), ('object', [1, 2]), ('complex64', [1j, 2j]),
    ('float64', [1e100, 2.0]), ('float32', [math.nan, 2.0]),
    ('float32', [math.inf, 2.0]),
])
def test_numpy_invalid_buffers_rejected(dtype, bad):
    """Wrong dtypes and out-of-range numbers cannot cross the Blender boundary."""
    np = pytest.importorskip('numpy')
    with pytest.raises(ValueError, match='Mesh Compute a'):
        normalize_mesh_result({'point_attributes': {'a': np.asarray(bad, dtype=dtype)}},
                              vertex_count=2, writes=('a',))


def test_numpy_shape_mismatch_rejected():
    """Only flat or N×3 positions and flat point attributes are accepted."""
    np = pytest.importorskip('numpy')
    with pytest.raises(ValueError, match='positions'):
        normalize_mesh_result({'positions': np.zeros((2, 6), np.float32)}, vertex_count=4, writes=())
    with pytest.raises(ValueError, match='a'):
        normalize_mesh_result({'point_attributes': {'a': np.ones((2, 2), np.float32)}},
                              vertex_count=4, writes=('a',))


def test_input_fast_path_rejects_nonfinite_and_accepts_valid():
    """Input validation remains finite after opportunistic NumPy acceleration."""
    pytest.importorskip('numpy')
    coords = array('f', [0, 0, 0, 1, 1, 1])
    m = MeshInputs(coords, {'height': array('f', [1, 2])}, 2)
    assert m.vertex_count == 2
    coords[1] = float('nan')
    with pytest.raises(ValueError, match='finite'):
        MeshInputs(coords, {}, 2)


def test_without_numpy_import_still_validates_native_arrays(monkeypatch):
    """The public array('f') contract works without a NumPy dependency."""
    import sys
    monkeypatch.setitem(sys.modules, 'numpy', None)
    source = array('f', [0, 1, 2, 3, 4, 5])
    mesh = MeshInputs(source, {}, 2)
    result = normalize_mesh_result({'positions': source}, vertex_count=2, writes=())
    assert list(result.positions) == list(mesh.positions)
    source[0] = float('nan')
    with pytest.raises(ValueError, match='finite'):
        MeshInputs(source, {}, 2)


class _FingerprintCollection(list):
    """Record native foreach_get calls while supplying deterministic Mesh data."""

    def __init__(self, name, values, events):
        """Retain a named native-like collection and its read log."""
        super().__init__(values)
        self.name, self.events = name, events

    def foreach_get(self, name, output):
        """Copy the same flat scalar/vector bytes as Blender's collection API."""
        self.events.append(('read', self.name, name, len(output)))
        values = []
        for item in self:
            value = getattr(item, name)
            values.extend(value if isinstance(value, tuple) else (value,))
        for index, value in enumerate(values):
            output[index] = value


class _FingerprintAttributes(list):
    """Record native lookups and optionally expose the original RNA fallback path."""

    def __init__(self, values, events, missing):
        """Retain ordered native attributes independently of lookup availability."""
        super().__init__(values)
        self.events, self.missing = events, missing

    def get(self, name):
        """Keep enumeration intact while simulating missing native material/UV lookups."""
        self.events.append(('lookup', name))
        return None if self.missing else next((item for item in self if item.name == name), None)


class _FingerprintExoticDatum:
    """Observe every scalar/vector/color fallback getter without a native numeric fast path."""

    def __init__(self, events):
        """Capture the read log for one unsupported native attribute kind."""
        self.events = events

    def __getattr__(self, name):
        """Return a tuple payload only for the original value fallback field."""
        self.events.append(('exotic', name))
        if name == 'value':
            return (11.0, 12.0)
        raise AttributeError(name)


def _fingerprint_mesh_fixture(missing=False):
    """Build deterministic topology, native layers, RNA fallbacks and material identity."""
    from types import SimpleNamespace as Record

    events = []
    def collection(name, values):
        """Create one native-like collection sharing the read log."""
        return _FingerprintCollection(name, values, events)
    positions = collection('position', [Record(vector=(1., 2., 3.)), Record(vector=(4., 5., 6.))])
    material = collection('material_index', [Record(value=1)])
    uv = collection('UV', [Record(vector=(.1, .2)), Record(vector=(.3, .4))])
    attributes = _FingerprintAttributes([
        Record(name='position', domain='POINT', data_type='FLOAT_VECTOR', data=positions),
        Record(name='material_index', domain='FACE', data_type='INT', data=material),
        Record(name='UV', domain='CORNER', data_type='FLOAT2', data=uv),
        Record(name='custom', domain='POINT', data_type='EXOTIC', data=[_FingerprintExoticDatum(events)]),
    ], events, missing)
    mesh = Record(vertices=[object(), object()], edges=[object()], loops=[object(), object()],
                  polygons=collection('polygons', [Record(loop_start=0, loop_total=2, material_index=1)]),
                  attributes=attributes,
                  uv_layers=[Record(name='UV', data=collection('uv_rna', [Record(uv=(.1, .2)), Record(uv=(.3, .4))]))],
                  materials=[None, Record(as_pointer=lambda: 17)])
    return mesh, events


@pytest.mark.parametrize(('missing', 'expected'), [(False, '1952b1f5fe64f7616092f7f21664c4af18b261216481ed97'), (True, '8fac5711156df8cb5c84f4bfacfb485534103a3e2602d3dc')])
def test_publication_fingerprint_preserves_exact_bytes_and_native_read_order(missing, expected):
    """Native dedup and RNA fallbacks retain the parent implementation's digest and read counts."""
    from NodeForge.blender.mesh_compute.runtime import _publication_fingerprint

    mesh, events = _fingerprint_mesh_fixture(missing)
    assert _publication_fingerprint(mesh) == expected
    expected_reads = [('read', 'polygons', 'loop_start', 1), ('read', 'polygons', 'loop_total', 1),
                      ('read', 'position', 'vector', 6), ('read', 'material_index', 'value', 1),
                      ('read', 'UV', 'vector', 4)]
    expected_reads += [('exotic', 'value')] * 3 + [('exotic', 'vector'), ('exotic', 'color')]
    expected_reads += [('lookup', 'material_index')]
    if missing:
        expected_reads += [('read', 'polygons', 'material_index', 1)]
    expected_reads += [('lookup', 'UV')]
    if missing:
        expected_reads += [('read', 'uv_rna', 'uv', 4)]
    assert events == expected_reads


def test_unchanged_runtime_result_is_read_before_evaluated_mesh_clear(monkeypatch):
    """The public skip path captures its result inside the temporary-mesh cleanup boundary."""
    import sys
    from contextlib import contextmanager
    from types import ModuleType, SimpleNamespace as Record
    from NodeForge.blender.mesh_compute import runtime

    events, result = [], object()

    class Proxy:
        """Observe result reads independently of evaluated-Mesh cleanup."""

        @property
        def data(self):
            """Record the exact read that produces the unchanged return value."""
            events.append('result read')
            return result

    @contextmanager
    def override(**kwargs):
        """Expose the original evaluated-scene override exit order."""
        try:
            yield
        finally:
            events.append('override exit')

    def unexpected(*args, **kwargs):
        """Reject callback, transport or publication work on unchanged input."""
        raise AssertionError('unchanged evaluation attempted publication')

    evaluated = Record(to_mesh=lambda **kwargs: object(), to_mesh_clear=lambda: events.append('mesh clear'))
    layer = Record(update=lambda: None)
    source_scene = Record(view_layers=[layer], frame_set=lambda *args, **kwargs: None)
    source_object = Record(update_tag=lambda **kwargs: None, evaluated_get=lambda graph: evaluated)
    owner = Record(data=object(), matrix_world=Record(copy=lambda: object()))
    prepared = Record(source_origin=None, scalar_keys={}, reads=(), writes=(), kernel=unexpected, result_proxy=Proxy())
    normalized = normalize_mesh_result({'positions': [0, 0, 0]}, vertex_count=1, writes=())
    binding = Record(modifier=object(), prepared=prepared, source_scene=source_scene, source_object=source_object,
                     group=object(), numerical_key='same', numerical_result=normalized,
                     publication_key='publication', last_published=result, status='READY', last_error=None)
    bpy = ModuleType('bpy')
    bpy.data = Record(objects=[])
    bpy.context = Record(scene=Record(frame_current=1, frame_subframe=0), temp_override=override,
                         evaluated_depsgraph_get=lambda: object())
    monkeypatch.setitem(sys.modules, 'bpy', bpy)
    monkeypatch.setattr(runtime, 'get_modifier_binding', lambda *args: binding)
    monkeypatch.setattr(runtime, '_modifier_identity', lambda modifier: -1)
    monkeypatch.setattr(runtime, '_GUARDED_MODIFIERS', set())
    monkeypatch.setattr(runtime, '_mirror_prefix_inputs', lambda binding: None)
    monkeypatch.setattr(runtime, 'runtime_parameters_from_evaluated', lambda *args: {})
    monkeypatch.setattr(runtime, 'mesh_inputs_from_evaluated', lambda *args: MeshInputs(array('f', [0, 0, 0]), {}, 1))
    monkeypatch.setattr(runtime, 'fingerprint_mesh_inputs', lambda *args, **kwargs: 'same')
    monkeypatch.setattr(runtime, '_publication_fingerprint', lambda mesh: 'publication')
    monkeypatch.setattr(runtime.direct_mesh_update, 'prepare_publication', unexpected)
    monkeypatch.setattr(runtime, '_tag_published_group', unexpected)
    assert runtime.evaluate_modifier_binding(owner, skip_unchanged=True) is result
    assert events == ['result read', 'mesh clear', 'override exit']
    assert binding.status == 'READY' and binding.last_published is result
    assert binding.numerical_result is normalized and binding.publication_key == 'publication'

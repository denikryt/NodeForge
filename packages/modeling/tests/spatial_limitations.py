"""Reproduce Rotation transport restrictions and probe native socket configurations."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import bpy

parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
work=tempfile.TemporaryDirectory()
packages.set_packages_dir_for_tests(Path(work.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
header='from packages import modeling as m\nfrom packages import nodes\n'
cases={
 'rotation_bundle':'''class Frame:
    origin: Vector
    rotation: Rotation
def main() -> Geometry:
    f = m.frame()
    b = Frame(f.origin, f.rotation)
    return m.transform(m.cube(), b.origin, b.rotation)
''',
 'rotation_runtime_if':'''def main(flag: Bool = True) -> Geometry:
    if flag:
        rr = m.orient((1,0,0))
    else:
        rr = m.orient()
    return m.transform(m.cube(),rotation=rr)
''',
 'rotation_repeat':'''def main(n: Int = 3) -> Geometry:
    rr = m.orient()
    for i in repeat_range(n):
        rr = nodes.rotate_rotation(rotation=rr,rotate_by=m.orient((1,0,0)))
    return m.transform(m.cube(),rotation=rr)
''',
 'runtime_vector_tuple':'''def main(q: Float = 1.0) -> Geometry:
    f = m.frame(direction=(q,0,1))
    return m.transform(m.cube(),f.origin,f.rotation)
''',
 'named_frame_parameter':'''def main() -> Geometry:
    f = m.frame()
    inv = m.inverse_frame(f)
    return m.transform(m.cube(),inv.origin,inv.rotation)
''',
}
results={}
for name,source in cases.items():
 try:
  compiler.create_expression_group(header+source,name)
  results[name]={'compiled':True}
 except Exception as exc:
  results[name]={'compiled':False,'error':str(exc)}
g=bpy.data.node_groups.new('rotation-capabilities','GeometryNodeTree')
out={}
for name,fn in [
 ('switch',lambda:g.nodes.new('GeometryNodeSwitch')),
 ('combine_bundle',lambda:g.nodes.new('NodeCombineBundle')),
 ('get_bundle',lambda:g.nodes.new('NodeGetBundleItem')),
 ('store_bundle',lambda:g.nodes.new('NodeStoreBundleItem')),
 ('repeat',lambda:g.nodes.new('GeometryNodeRepeatOutput'))]:
 try:
  n=fn()
  if name=='switch': n.input_type='ROTATION'
  elif name=='combine_bundle': n.bundle_items.new('ROTATION','test')
  elif name in ('get_bundle','store_bundle'): n.socket_type='ROTATION'
  elif name=='repeat': n.repeat_items.new('ROTATION','test')
  out[name]={'supported':True}
 except Exception as e:out[name]={'supported':False,'error':str(e)}

(args.output/'limitations_probe.json').write_text(json.dumps({'nodeforge':results,'native_socket_configuration':out},indent=2))
assert results['rotation_bundle']['compiled'],results
assert all(not x['compiled'] for name,x in results.items() if name != 'rotation_bundle'),results
assert all(x['supported'] for x in out.values()),out
assert 'unsupported type ROTATION' in results['rotation_repeat']['error']
print('PASS confirmed class Rotation fields and remaining compiler restrictions')

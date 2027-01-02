import bpy,sys,tempfile,json,argparse
from pathlib import Path
parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.workflow import compiler
from NodeForge.environment import packages
tmp=tempfile.TemporaryDirectory();packages.set_packages_dir_for_tests(Path(tmp.name))
packages.install_package_zip(args.package)
bpy.ops.wm.read_factory_settings(use_empty=True)
out=[]
for grouped in (False,True):
 for both in (False,True):
  src='from packages import modeling as m\ndef main(o: Vector = (0,0,0)) -> Geometry:\n    parts = m.split(m.box(2,3,4),o'+(',__inline__=False' if grouped else '')+')\n    return '+('join([parts.negative,parts.positive])' if both else 'parts.negative')
  group=compiler.create_expression_group(src,'split'+str(grouped)+str(both))
  live=set();pending=[n for n in group.nodes if n.bl_idname=='NodeGroupOutput']
  while pending:
   n=pending.pop()
   if n in live:continue
   live.add(n)
   pending.extend(l.from_node for s in n.inputs if s.enabled for l in s.links if l.is_valid)
  dead=[n.bl_idname for n in group.nodes if n not in live and n.bl_idname not in ('NodeFrame','NodeGroupInput')]
  out.append(dict(grouped=grouped,both_outputs_used=both,nodes=len(group.nodes),unused=dead))
(args.output/'split_graph.json').write_text(json.dumps(out,indent=2))
print(out,flush=True)

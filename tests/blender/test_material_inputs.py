"""Blender integration coverage for runtime Material values."""

import bpy

from helpers import check, compile_group, expect_compile_error


def _interface_socket(group, name, in_out):
    return next(
        item
        for item in group.interface.items_tree
        if getattr(item, "item_type", None) == "SOCKET"
        and getattr(item, "name", None) == name
        and getattr(item, "in_out", None) == in_out
    )


def test_input_material_wires_set_material_and_preserves_named_material_mode():
    group = compile_group('''
def nf_fixture(mat: Material['Surface Material']):
    geo = set_material(cube(1.0), mat)
    geometry = geo
    return (geometry,)
''', "NFTest_runtime_material")
    iface = _interface_socket(group, "Surface Material", "INPUT")
    check(iface.socket_type == "NodeSocketMaterial", "input(Material) did not create a Material interface socket")
    set_node = next(node for node in group.nodes if node.bl_idname == "GeometryNodeSetMaterial")
    check(set_node.inputs["Material"].is_linked, "runtime Material input was not linked")
    check(set_node.inputs["Material"].bl_idname == "NodeSocketMaterial", "Material socket type changed")

    named = compile_group('''
def nf_fixture():
    geo = set_material(cube(1.0), "NFTest Named Material")
    geometry = geo
    return (geometry,)
''', "NFTest_named_material_compat")
    named_node = next(node for node in named.nodes if node.bl_idname == "GeometryNodeSetMaterial")
    check(named_node.inputs["Material"].default_value == bpy.data.materials["NFTest Named Material"], "named material compatibility failed")




def test_set_material_rejects_non_material_runtime_value():
    expect_compile_error('''
def nf_fixture(value: Float['Value']):
    geo = set_material(cube(1.0), value)
    geometry = geo
    return (geometry,)
''', "NFTest_bad_runtime_material")

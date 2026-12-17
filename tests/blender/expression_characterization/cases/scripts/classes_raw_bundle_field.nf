class Wrapper:
    data: Bundle
    width: Float
raw = node("NodeCombineBundle", output="Bundle", typ=Bundle)
raw = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":raw,"Path":"value","Item":2.0}, output="Bundle", typ=Bundle)
wrapper = Wrapper(raw, 7.0)
old = wrapper
replacement = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":raw,"Path":"value","Item":4.0}, output="Bundle", typ=Bundle)
wrapper.data = replacement
a = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":old.data,"Path":"value"}, output="Item", typ=Float)
b = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":wrapper.data,"Path":"value"}, output="Item", typ=Float)
output(point(vector(a,b,wrapper.width)))

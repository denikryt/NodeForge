path = input("nested/value")
count = input(3)
state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
state = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":state,"Path":"nested/value","Item":1.0}, output="Bundle", typ=Bundle)
for i in repeat_range(count):
    value = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":state,"Path":path}, output="Item", typ=Float)
    state = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":state,"Path":path,"Item":value+1.0}, output="Bundle", typ=Bundle)
value = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":state,"Path":path}, output="Item", typ=Float)
output(point(vector(value,0,0)))

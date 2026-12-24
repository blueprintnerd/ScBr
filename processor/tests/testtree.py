from ..tree import process_html

html = "<div><h1>Scutoid</h1><p>ScBr</p></div>"
tree = process_html(html)

def show(node, depth=0):
    print(" " * depth + node.tag)
    for child in node.children:
        show(child, depth + 1)

show(tree)
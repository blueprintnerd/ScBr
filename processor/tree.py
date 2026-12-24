VOID = {"area", "base", "br", "col", "hr", "img", "input",
        "link", "meta", "source", "track", "wbr"}
#TODO: Parse the structure into a format easier to write code for
class Node:

    def __init__(self, tag, tstatus=False):
        self.tag = tag
        self.tstatus = tstatus
        self.children = []

def process_html(html):
    root = Node("document")
    stack = [root]
    buffer = ""
    intag = False
    closingtag = False

    for i, char in enumerate(html):
        if char == "<":
            if buffer.strip():
                stack[-1].children.append(Node(buffer.strip(), tstatus=True))
            buffer = ""
            intag = True
            closingtag = html[i+1:i+2] == "/"

        elif char == ">" and intag:
            tag_name = buffer.split()[0].rstrip("/").lower()

            if closingtag:
                if len(stack) > 1:
                    stack.pop()
            elif not tag_name.startswith("!"):
                new_node = Node(tag_name)
                stack[-1].children.append(new_node)
                if tag_name not in VOID:
                    stack.append(new_node)

            buffer = ""
            intag = False


        else:
            buffer += char
    return root

def show(node, depth=0):
    print(" " * depth + node.tag)
    for child in node.children:
        show(child, depth + 1)


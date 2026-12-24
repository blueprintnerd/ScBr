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

    for char in html:
        if char == "<":
            if buffer.strip():
                stack[-1].children.append(Node(buffer.strip(), tstatus=True))
            buffer = ""
            intag = True
            closingtag = False

        elif char == ">":
            tag_name = buffer.split()[0]

            if closingtag:
                stack.pop()
            else:
                new_node = Node(tag_name)
                stack[-1].children.append(new_node)
                stack.append(new_node)

            buffer = ""
            intag = False


        else:
            buffer += char
    return root


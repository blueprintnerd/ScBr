from ..tree import process_html, show

html = "<div><h1>Scutoid</h1><p>ScBr</p></div>"
tree = process_html(html)

show(tree)
from net.pull import pull_webpage
from ..tree import process_html, show

def test_wrp():
    # TODO: test the new engine with a complex page
    rpage = pull_webpage("https://google.com")
    if rpage is None:
        return
    rput = process_html(rpage)
    show(rput)

if __name__ == "__main__":
    test_wrp()

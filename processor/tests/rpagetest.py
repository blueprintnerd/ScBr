from net.pull import pull_webpage
from ..tree import process_html

def test_wrp():
    # TODO: test the new engine with a complex page
    rpage = pull_webpage("http://frogfind.de")
    rput = process_html(rpage)
    print(rput)

if __name__ == "__main__":
    test_wrp()

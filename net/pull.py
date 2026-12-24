import platform
import sys
import requests
from bs4 import BeautifulSoup

def pull_webpage(url):
    system = platform.system()
    if system == "Java":
        print("man just hop off")
        sys.exit(1)
    elif system == "Windows":
        os_info = "(Windows NT 10.0; Win64; x64)"
    elif system == "Darwin":
        os_info = "(Macintosh; Intel Mac OS X 10_15_7)"
    else:
        os_info = "(X11; Linux x86_64)"

    headers = {
        "User-Agent": f"ScutoidBrowser/0.1 {os_info}"
    }

    try:
        response = requests.get(url, timeout=5, headers=headers)
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"Failed to get page: {e}")
        return None

    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["img", "video", "script", "style", "iframe", "embed", "canvas", "svg", "audio"]):
        tag.decompose()

    return str(soup)

if __name__ == "__main__":
    html = pull_webpage("https://google.com")
    if html:
        print(html)
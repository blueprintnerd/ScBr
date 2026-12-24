import requests
from bs4 import BeautifulSoup

def pull_webpage(url):
    try:
        response = requests.get(url, timeout=5)
        response.raise_for_status()
    except requests.RequestException as e:
        print(f"Request failed: {e}")
        return None

    soup = BeautifulSoup(response.text, "html.parser")
    
    for tag in soup(["img", "video", "script"]):
        tag.decompose()
        
    return str(soup)

if __name__ == "__main__":
    html = pull_webpage("http://192.168.1.73:8082")
    if html:
        print(html)
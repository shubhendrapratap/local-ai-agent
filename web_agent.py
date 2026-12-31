import ollama
import requests
from bs4 import BeautifulSoup
from ddgs import DDGS

def search_web(query: str) -> str:
    """Search the internet for a query and return the top results with links and snippets."""
    results = DDGS().text(query, max_results=5)
    if not results:
        return "No results found."
    lines = []
    for r in results:
        lines.append(f"- {r['title']}\n  {r['href']}\n  {r['body']}")
    return "\n".join(lines)

def fetch_page(url: str) -> str:
    """Fetch a web page by URL and return its visible text."""
    r = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return soup.get_text(separator=" ", strip=True)[:4000]

TOOLS = {"search_web": search_web, "fetch_page": fetch_page}

messages = [{
    "role": "system",
    "content": "You are a helpful assistant with internet access. "
               "For questions about current events, prices, or facts you are not sure of, "
               "use search_web first, then fetch_page on the most relevant link if you need more detail. "
               "Cite the sources you used.",
}]

while True:
    question = input("\nAsk a question (or 'exit'): ").strip()
    if question.lower() == "exit":
        break
    messages.append({"role": "user", "content": question})

    while True:
        resp = ollama.chat(model="gemma-agent", messages=messages, tools=list(TOOLS.values()))
        msg = resp["message"]
        messages.append(msg)

        if not msg.get("tool_calls"):
            print("\n" + msg["content"])
            break

        for call in msg["tool_calls"]:
            name = call["function"]["name"]
            args = call["function"]["arguments"]
            print(f"[using {name}: {args}]")
            func = TOOLS.get(name)
            try:
                result = func(**args) if func else f"Unknown tool: {name}"
            except Exception as e:
                result = f"Tool error: {e}"
            messages.append({"role": "tool", "content": result, "name": name})

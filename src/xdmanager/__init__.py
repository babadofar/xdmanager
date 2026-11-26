"""minilogue xd patch manager."""


def main() -> None:
    import argparse
    import webbrowser

    import uvicorn

    from .server import create_app

    ap = argparse.ArgumentParser(prog="xdmanager")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    if not args.no_browser:
        webbrowser.open(url)
    print(f"xdmanager running at {url}")
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")

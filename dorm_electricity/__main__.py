import sys


def main():
    from .edge import native_main
    # Edge uses the Chromium extension URL scheme for native messaging.
    if len(sys.argv) > 1 and sys.argv[1].startswith("chrome-extension://"):
        native_main()
        return
    from .desktop import run
    run(background="--background" in sys.argv, refresh_on_start="--restore-window" not in sys.argv)


if __name__ == "__main__":
    main()

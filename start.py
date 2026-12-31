"""Keep the original command line while sharing one implementation with faiLauncher."""
from faiLauncher.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

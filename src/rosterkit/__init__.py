import sys


def main() -> None:
    """Launch the GUI. Optional argument: path to a roster config JSON."""
    from .gui import run

    run(sys.argv[1] if len(sys.argv) > 1 else None)

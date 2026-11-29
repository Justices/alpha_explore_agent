"""Run the Alpha research command line."""

from alpha_research.cli import main
from alpha_research.state.launch_lifecycle import run_child

if __name__ == "__main__":
    raise SystemExit(run_child(main))

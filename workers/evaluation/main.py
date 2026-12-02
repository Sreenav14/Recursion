"""Score the fixed benchmark in an offline worker process."""

import sys

from research.cli import main

if __name__ == "__main__":
    main(["evaluate-smoke", *sys.argv[1:]])

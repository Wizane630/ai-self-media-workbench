import sys

from workbench.__main__ import main
from workbench.platforms import SourceError


if __name__ == "__main__":
    try:
        main()
    except (SourceError, OSError, ValueError) as error:
        print(str(error))
        sys.exit(1)

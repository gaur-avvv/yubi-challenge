"""Enable ``python -m yuguard`` when ``src`` is on ``PYTHONPATH``."""
from .cli import main

raise SystemExit(main())

#!/usr/bin/env python3
"""Benutzer der Webapp per SSH verwalten.

  .venv/bin/python users.py list
  .venv/bin/python users.py add NAME --role admin
  .venv/bin/python users.py passwd NAME
  .venv/bin/python users.py delete NAME
"""
from inklang.users import _cli

if __name__ == "__main__":
    _cli()

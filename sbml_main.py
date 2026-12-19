"""legacy-compatible entry point: ``python sbml_main.py -E|-P file``.

Thin shim over :mod:`sbml.cli`.  By default it uses the extended, conventional-precedence
language; pass ``--legacy`` to reproduce the original baseline front end bit-for-bit.
"""

from sbml.cli import entry

if __name__ == "__main__":
    entry()

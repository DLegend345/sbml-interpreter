"""Test configuration."""

import sys

# Deep SBML recursion needs a deep host stack.  Set it once at collection time so that
# Hypothesis does not see the limit change in the middle of a test.
sys.setrecursionlimit(30000)

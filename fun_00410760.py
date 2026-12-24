"""Alias mantido pros imports antigos; o codigo mora em date_seed.py."""

import sys as _sys

import date_seed as _mod

_sys.modules[__name__] = _mod

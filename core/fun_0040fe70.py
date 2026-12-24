"""Alias mantido pros imports antigos; o codigo mora em xor_payload.py."""

import sys as _sys

import xor_payload as _mod

_sys.modules[__name__] = _mod

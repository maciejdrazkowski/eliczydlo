"""Rejestr kluczy porównania modułu faktury po stronie starego programu.

Sposób wystawienia faktury nie ma jeszcze pary w starym programie, więc rejestr jest pusty.
"""

from __future__ import annotations

# Klucz to nazwa z przykładów modułu, a wartość to funkcja starego programu. Dopisuje ją krok, który dodaje parę.
KLUCZE: dict[str, str] = {}

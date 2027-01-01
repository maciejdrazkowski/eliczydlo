"""Rejestr kluczy porównania modułu faktury po stronie nowego silnika.

Sposób wystawienia faktury nie ma jeszcze pary w starym programie, więc rejestr jest pusty.
"""

from __future__ import annotations

# Klucz to nazwa z przykładów modułu, a wartość to nazwa reguły w nowym silniku. Dopisuje ją krok, który dodaje parę.
KLUCZE: dict[str, str] = {}

"""Podstawy Ordynacji podatkowej, na które powołują się reguły wielu modułów."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Art. 63 § 1 zaokrągla podstawy i kwoty podatków do pełnych złotych od 50 groszy w górę.
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")

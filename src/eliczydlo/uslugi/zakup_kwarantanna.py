"""Kwarantanna XSD faktury zakupu z KSeF: jedna odmowa dla każdej drogi, która wchodzi do ksiąg.

Faktura z KSeF, której XML nie przeszedł walidacji XSD FA(3), zostaje w bazie jako dowód
(`status_walidacji_xsd='blad'`), ale dokument o błędnej strukturze nie wchodzi do KPiR, ksiąg
ani rejestru VAT. Tę odmowę wołają wszystkie drogi, które zapisują fakturę zakupu w księgach:
zaksięgowanie w KPiR, dekret w księgach, wpis pojazdu (art. 86a) i przyjęcie środka trwałego,
z którego potem idą odpisy do KPiR. Każda droga woła tę samą funkcję, żeby odmowa nie dała się
obejść inną drogą.

Faktura spoza KSeF (`zrodlo = 'poza_ksef'`) nie ma XML do walidacji, więc reguła jej nie dotyczy.
"""

from __future__ import annotations

import sqlite3

from eliczydlo.bledy import NieprawidloweDaneError


def wymagaj_xsd_zakupu(conn: sqlite3.Connection, faktura_zakupu_id: int) -> None:
    """Odmawia, gdy faktura zakupu z KSeF nie ma `ok` z walidacji XSD FA(3).

    Brak wiersza nie jest tu odmową: wołający sprawdza istnienie faktury własnym komunikatem."""
    wiersz = conn.execute(
        "SELECT zrodlo, status_walidacji_xsd, nr_ksef FROM faktura_zakupu WHERE id = ?",
        (faktura_zakupu_id,),
    ).fetchone()
    if wiersz is None:
        return
    if wiersz[0] == "ksef" and wiersz[1] != "ok":
        raise NieprawidloweDaneError(
            f"Faktura zakupu id={faktura_zakupu_id} (KSeF {wiersz[2]}) nie przeszła walidacji XSD FA(3) "
            "i jest w kwarantannie: dokument o błędnej strukturze nie wchodzi do KPiR, ksiąg ani rejestru VAT. "
            "Błędy walidacji są we wpisie dziennika zdarzeń `ksef_pull_kwarantanna` z tym numerem KSeF.",
            kod="faktury.faktura_zakupu_xsd",
        )

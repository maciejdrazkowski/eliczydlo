"""Cofnięcie odwrócenia nkup, które wywołała wpłata składek płatnika.

Odwrócenie powstaje w dniu wpłaty, która domyka należne DRA po terminie (`uslugi.place`,
`_odwroc_nkup_po_wplacie`). Gdy tej wpłaty nie ma, składki nie są zapłacone w całości, więc
koszt z nkup wraca do kosztów CIT: odwrócenie zdejmuje się razem z wpłatą. Odwrócenie zostaje,
gdy wpłaty tej DRA do dnia odwrócenia nadal domykają należne, bo wtedy wpłata go nie wywołała.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import zus as uslugi_zus


def cofnij_przy_usunieciu_wplaty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wplata: podatki_wplaty.Wplata
) -> None:
    """Zdejmuje odwrócenie nkup DRA `wplata.okres`, gdy usunięcie `wplata` je wywołuje.

    Wołający ma otwartą transakcję i usuwa wpłatę zaraz po tym. Każda odmowa przychodzi przed
    jakimkolwiek zapisem. Gdy wpłaty do dnia odwrócenia domykają należne, nic nie robi.
    """
    if wplata.rodzaj != podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
        return
    odwrocenie = conn.execute(
        "SELECT o.roznica_id, r.data_ujecia, r.okres_id FROM odwrocenie_nkup AS o "
        "JOIN nkup_dra AS n ON n.roznica_id = o.nkup_roznica_id "
        "JOIN roznica_podatkowa AS r ON r.id = o.roznica_id "
        "WHERE n.dra_okres = ?",
        (wplata.okres,),
    ).fetchone()
    if odwrocenie is None:
        return
    roznica_id, data_ujecia_tekst, okres_id = odwrocenie
    data_ujecia = date.fromisoformat(str(data_ujecia_tekst))
    inne = [
        (Decimal(str(kwota)), date.fromisoformat(str(data)))
        for kwota, data in conn.execute(
            "SELECT kwota, data_wplaty FROM wplata WHERE rodzaj = ? AND okres = ? AND id <> ?",
            (wplata.rodzaj, wplata.okres, wplata.id),
        ).fetchall()
    ]
    nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, wplata.okres, data_ujecia)
    if sum((kwota for kwota, data in inne if data <= data_ujecia), Decimal("0")) >= nalezne:
        return
    opis = f"korekta #{roznica_id} z {data_ujecia:%d.%m.%Y}"
    if ksiegi_zamkniecie.pieczec(conn, okres_id) is not None:
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} wywołała odwrócenie nkup za DRA {wplata.okres} ({opis}), a jego "
            "okres obrotowy jest zamknięty. Korekta weszła do zeznania, więc program jej nie usuwa "
            "i wpłaty nie cofa.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze; korektę dochodu robi się poza programem.",
            kod="podatki.wplata_odwrocenie_zamkniety_okres",
        )
    if sum((kwota for kwota, _ in inne), Decimal("0")) >= nalezne:
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} wywołała odwrócenie nkup za DRA {wplata.okres} ({opis}). Należne "
            "domykają dopiero wpłaty późniejsze, więc program nie przenosi odwrócenia na inną datę.\n"
            f"CO ZROBIĆ: usuń korektę poleceniem `python -m eliczydlo cit roznica usun --id "
            f"{roznica_id}`, potem usuń wpłatę.",
            kod="podatki.wplata_odwrocenie_nkup_pozniejsze",
        )
    conn.execute("DELETE FROM odwrocenie_nkup WHERE roznica_id = ?", (roznica_id,))
    podatki_cit.usun_roznice(conn, roznica_id)

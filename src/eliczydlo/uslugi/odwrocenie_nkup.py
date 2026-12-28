"""Cofnięcie odwrócenia nkup, które wywołała wpłata składek płatnika.

Odwrócenie powstaje w dniu wpłaty, która domyka należne DRA po terminie (`uslugi.place`,
`_odwroc_nkup_po_wplacie`). Gdy tej wpłaty nie ma, składki nie są zapłacone w całości, więc
koszt zostaje w nkup, a odwrócenie zdejmuje się razem z wpłatą. Odwrócenie zostaje,
gdy wpłaty tej DRA do dnia odwrócenia nadal domykają należne, bo wtedy wpłata go nie wywołała.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.uslugi import zus as uslugi_zus
from eliczydlo.zlozenia import model as zlozenia_model


def cofnij_przy_usunieciu_wplaty(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, wplata: podatki_wplaty.Wplata
) -> None:
    """Zdejmuje odwrócenia nkup DRA `wplata.okres` (po jednym na każdy miesiąc należności), gdy usunięcie `wplata`
    je wywołuje.

    Wołający ma otwartą transakcję i usuwa wpłatę zaraz po tym. Wszystkie odmowy przychodzą przed pierwszym DELETE:
    najpierw sprawdza się każde odwrócenie, dopiero potem zdejmuje. Odwrócenie, którego wpłaty do dnia odwrócenia
    nadal domykają należne, zostaje, bo wpłata go nie wywołała.
    """
    if wplata.rodzaj != podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA:
        return
    odwrocenia = conn.execute(
        "SELECT o.roznica_id, r.data_ujecia, r.okres_id FROM odwrocenie_nkup AS o "
        "JOIN nkup_dra AS n ON n.roznica_id = o.nkup_roznica_id "
        "JOIN roznica_podatkowa AS r ON r.id = o.roznica_id "
        "WHERE n.dra_okres = ? ORDER BY o.roznica_id",
        (wplata.okres,),
    ).fetchall()
    if not odwrocenia:
        return
    inne = [
        (int(id_), Decimal(str(kwota)), date.fromisoformat(str(data)))
        for id_, kwota, data in conn.execute(
            "SELECT id, kwota, data_wplaty FROM wplata WHERE rodzaj = ? AND okres = ? AND id <> ?",
            (wplata.rodzaj, wplata.okres, wplata.id),
        ).fetchall()
    ]
    do_zdjecia: list[int] = []
    for roznica_id, data_ujecia_tekst, okres_id in odwrocenia:
        data_ujecia = date.fromisoformat(str(data_ujecia_tekst))
        nalezne = uslugi_zus.kwota_dra_do_zaplaty(cfg, conn, wplata.okres, data_ujecia)
        if sum((kwota for _, kwota, data in inne if data <= data_ujecia), Decimal("0")) >= nalezne:
            continue
        _sprawdz_zdjecie_odwrocenia(
            conn,
            wplata=wplata,
            inne=inne,
            roznica_id=roznica_id,
            data_ujecia=data_ujecia,
            okres_id=okres_id,
            nalezne=nalezne,
        )
        do_zdjecia.append(roznica_id)
    for roznica_id in do_zdjecia:
        conn.execute("DELETE FROM odwrocenie_nkup WHERE roznica_id = ?", (roznica_id,))
        podatki_cit.usun_roznice(conn, roznica_id)


def _sprawdz_zdjecie_odwrocenia(
    conn: sqlite3.Connection,
    *,
    wplata: podatki_wplaty.Wplata,
    inne: list[tuple[int, Decimal, date]],
    roznica_id: int,
    data_ujecia: date,
    okres_id: int,
    nalezne: Decimal,
) -> None:
    """Odmawia, gdy odwrócenia `roznica_id` nie wolno zdjąć. Nic nie zapisuje."""
    opis = f"korekta #{roznica_id} z {data_ujecia:%d.%m.%Y}"
    okres_korekty = ksiegi_model.okres_po_id(conn, okres_id)
    # Korekta za rok, za który złożono CIT-8, weszła do zeznania, nawet gdy księgi tego okresu
    # jeszcze nie są zamknięte: jej usunięcie rozjechałoby się ze złożonym zeznaniem.
    if ksiegi_zamkniecie.pieczec(conn, okres_id) is not None or zlozenia_model.zlozono_warunkiem(
        conn, zlozenia_model.WARUNEK_CIT8, str(okres_korekty.data_od.year)
    ):
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} wywołała odwrócenie nkup za DRA {wplata.okres} ({opis}), a jego "
            "okres obrotowy jest zamknięty albo za jego rok złożono CIT-8. Korekta weszła do zeznania, "
            "więc program jej nie usuwa i wpłaty nie cofa.\n"
            "CO ZROBIĆ: wpłata zostaje w rejestrze; korektę dochodu robi się poza programem.",
            kod="podatki.wplata_odwrocenie_zamkniety_okres",
        )
    if sum((kwota for _, kwota, _ in inne), Decimal("0")) >= nalezne:
        # Wpłaty do dnia odwrócenia nie domykają należnych (sprawdzono wyżej), więc przeszkadzają tylko późniejsze.
        pozniejsze_ids = ", ".join(f"#{id_}" for id_, _, data in inne if data > data_ujecia)
        raise NieprawidloweDaneError(
            f"Wpłata {wplata.id} wywołała odwrócenie nkup za DRA {wplata.okres} ({opis}). Wpłaty tego okresu "
            f"do dnia {data_ujecia:%d.%m.%Y} nie domykają należnych, a późniejsze ({pozniejsze_ids}) domykają, "
            "więc program nie przenosi odwrócenia na inną datę.\n"
            f"CO ZROBIĆ: usuń wpłaty {pozniejsze_ids}, potem wpłatę {wplata.id}, a wpłaty {pozniejsze_ids} wpisz "
            "ponownie. Zapis wpłaty, która domyka należne, odtwarza odwrócenie w jej dniu. Korekty "
            f"nr {roznica_id} nie usuwa się ręcznie, bo to usunięcie wpłaty zdejmuje ją razem z nkup.",
            kod="podatki.wplata_odwrocenie_nkup_pozniejsze",
        )

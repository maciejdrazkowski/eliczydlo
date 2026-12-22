"""Przypomnienie o informacji o cenach transferowych (TPR) w terminarzu.

Tor JDG/PIT: w roku R istnieje co najmniej jeden wiersz `rejestr_vat_sprzedaz`
ze znacznikiem `tp = 1` (nabywca powiązany) → pozycja z terminem 30.11.R+1.
Brak takiego wiersza → pozycji nie ma. Podstawa prawna i zastrzeżenia:
komentarz przy `terminarz.model.tpr_jdg`. Rok bierze się z wcześniejszej z dwóch dat: sprzedaży (wykonania usługi, wydania rzeczy) i wystawienia faktury,
nie z `okres` wiersza: okres VAT przesuwa się na wystawienie. Przychód PIT powstaje najpóźniej w dniu wystawienia
faktury (art. 14 ust. 1c PIT, art. 12 ust. 3a CIT), więc faktura wystawiona 30.12, a wykonana 4.01 należy do roku
wystawienia (2026).

Usługa rozliczana w okresach rozliczeniowych (art. 14 ust. 1e PIT, art. 12 ust. 3c CIT) ma przychód w ostatnim
dniu okresu, czyli w dacie sprzedaży na fakturze, więc jej rok bierze się z daty sprzedaży, nie z wystawienia.
Faktura, której wpis w KPiR wypada w innym dniu niż wystawienie (zaliczka wykonana później), daje dodatkowo
dzień tego wpisu. Termin za rok wystawienia zostaje, a rok wpisu dostaje własny termin.

Tor spółki (księgi handlowe, CIT): okres obrotowy, w którym jest sprzedaż
z `tp = 1`, daje pozycję z terminem koniec jedenastego miesiąca po `data_do`
okresu (`terminarz.model.tpr_spolka`). Okres przypisuje się po dacie przychodu
(`_DATA_PRZYCHODU` i wpis KPiR, jeśli jest), tak jak dekret przypisuje się do okresu po dacie
operacji. Sprzedaż z `tp = 1` spoza każdego okresu nie ma terminu, więc
`terminy_tpr_spolki` zwraca ją osobno jako brak.

Wiersze faktur korygujących (`faktura_sprzedazy.koryguje_fakture_id`) są pomijane:
korekta dziedziczy `tp` z faktury korygowanej, ale przy `TypKorekty` = 2 dostaje
okres z daty wystawienia korekty, więc korekta wystawiona w styczniu R+1 wskazałaby
rok R+1, w którym sprzedaży TP nie było. Rok R niesie wiersz faktury pierwotnej.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import date

from eliczydlo.core.config import Konfiguracja
from eliczydlo.ksiegi.model import OkresObrotowy
from eliczydlo.terminarz import model as terminarz_model
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty

__all__ = [
    "daty_sprzedazy_tp",
    "lata_ze_znacznikiem_tp",
    "terminy_tpr",
    "terminy_tpr_spolki",
]


#: Data przychodu wiersza. Zwykła faktura: wcześniejsza z daty sprzedaży i wystawienia (art. 14 ust. 1c PIT,
#: art. 12 ust. 3a CIT). Usługa okresowa: ostatni dzień okresu, czyli data sprzedaży (art. 14 ust. 1e PIT,
#: art. 12 ust. 3c CIT). `COALESCE(MIN(a, b), a, b)` działa też, gdy jedna z dat jest pusta (MIN z NULL-em daje NULL).
_DATA_PRZYCHODU = (
    "CASE WHEN f.usluga_okresowa = 1 THEN COALESCE(r.data_sprzedazy, r.data_wystawienia) "
    "ELSE COALESCE(MIN(r.data_sprzedazy, r.data_wystawienia), r.data_sprzedazy, r.data_wystawienia) END"
)

#: Daty przychodu faktur z `tp = 1` bez korekt, bez powtórzeń. Oprócz daty z rejestru dochodzi dzień wpisu
#: w KPiR faktury (`zrodlo_typ = 'faktura_sprzedazy'`): zaliczka wykonana w innym roku niż wystawienie ma przychód
#: dopiero w dniu wykonania.
_DATY_TP_SQL = (
    f"SELECT {_DATA_PRZYCHODU} "
    "FROM rejestr_vat_sprzedaz r "
    "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
    "WHERE r.tp = 1 AND f.koryguje_fakture_id IS NULL "
    "UNION "
    "SELECT k.data_zdarzenia "
    "FROM kpir_wpis k "
    "JOIN rejestr_vat_sprzedaz r ON r.faktura_sprzedazy_id = k.zrodlo_id "
    "JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
    "WHERE k.zrodlo_typ = 'faktura_sprzedazy' AND r.tp = 1 AND f.koryguje_fakture_id IS NULL "
    "ORDER BY 1"
)


def daty_sprzedazy_tp(conn: sqlite3.Connection) -> list[date]:
    """Rosnąco, bez powtórzeń: data przychodu każdej faktury z `tp = 1` (patrz `_DATA_PRZYCHODU`
    i wpis KPiR), z pominięciem korekt."""
    wiersze = conn.execute(_DATY_TP_SQL).fetchall()
    return [date.fromisoformat(w[0]) for w in wiersze]


def lata_ze_znacznikiem_tp(conn: sqlite3.Connection) -> list[int]:
    """Lata (rosnąco), w których przychód ma choć jeden wiersz z `tp = 1`, bez korekt.
    Rok z tych samych dat co `daty_sprzedazy_tp`."""
    return sorted({d.year for d in daty_sprzedazy_tp(conn)})


def terminy_tpr(cfg: Konfiguracja, conn: sqlite3.Connection) -> list[tuple[date, str]]:
    """Terminy TPR toru JDG (data ustawowa, opis) dla `terminarz.najblizsze(
    terminy_jednorazowe=...)`; puste dla spółki (jej terminy liczy
    `terminy_tpr_spolki`) i dla JDG bez znacznika TP. Terminy już minięte
    odfiltruje `najblizsze`, tu nie."""
    if uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        return []
    return terminarz_model.tpr_jdg(lata_ze_znacznikiem_tp(conn))


def terminy_tpr_spolki(
    conn: sqlite3.Connection, okresy: Sequence[OkresObrotowy]
) -> tuple[list[tuple[date, str, str]], date | None]:
    """`(terminy, najwcześniejsza sprzedaż bez okresu)` dla spółki.

    Każdy termin to `(data ustawowa, opis, rok okresu)`: rok (`RRRR`) wchodzi do polecenia
    odnotowania, bo rejestr złożeń wymaga okresu. Termin dostaje każdy okres z `okresy`, w którym jest sprzedaż z TP.
    Sprzedaż z TP, której data nie wpada w żaden z `okresy`, nie ma terminu:
    zwraca się jej najwcześniejszą datę, żeby wołający pokazał brak zamiast
    milczeć. `okresy` przychodzą przycięte do dnia zakończenia podmiotu, tak jak
    dla CIT-8."""
    daty = daty_sprzedazy_tp(conn)
    z_tp = [o for o in okresy if any(o.data_od <= d <= o.data_do for d in daty)]
    bez_okresu = [d for d in daty if not any(o.data_od <= d <= o.data_do for o in okresy)]
    terminy = terminarz_model.tpr_spolka([(o.nazwa, o.data_do) for o in z_tp])
    wynik = [
        (data, opis, str(o.data_od.year))
        for (data, opis), o in zip(terminy, z_tp, strict=True)
    ]
    return wynik, min(bez_okresu, default=None)

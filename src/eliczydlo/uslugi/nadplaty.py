"""Nadpłaty z korekt deklaracji VAT: pozycja zwrotu z terminem według art. 77 § 1 OP.

Nadpłata powstaje, gdy wpłacony VAT za okres przewyższa należność z deklaracji po korekcie.
Kwotę P_51 bierze się ze złożenia korekty, a nie z `jpk_v7m_deklaracja`: ta jest nadpisywana przy każdym
generowaniu, także szkicu. Wysłany plik niesie P_51 w `jpk_v7m_wysylka.p_51_do_zaplaty`, a złożenie
odnotowane poza programem w `zlozenie.kwota`. Brak kwoty daje pozycję bez kwoty z opisem, a nie zgadniętą kwotę.

Termin zwrotu (art. 77 § 2 pkt 3 OP i § 1 pkt 6 lit. a OP w brzmieniu z ustawy z 29.05.2026, Dz.U. 2026 poz. 846):
- korekta złożona do upływu terminu na deklarację: 3 miesiące od jej złożenia (§ 2 pkt 3);
- korekta po terminie złożona przed 1.10.2026: 3 miesiące od jej złożenia (§ 2 pkt 3, art. 22 tej ustawy);
- korekta po terminie złożona od 1.10.2026: 2 miesiące od jej złożenia, nie wcześniej niż 3 miesiące od złożenia
  deklaracji pierwotnej (§ 1 pkt 6 lit. a).
Termin przypadający w dzień wolny przesuwa się na dzień roboczy (art. 12 § 5 OP).
Program liczy termin tylko z korekty. Wniosek o stwierdzenie nadpłaty (w dawnym brzmieniu art. 77 § 1 pkt 6:
2 miesiące od wniosku, nie wcześniej niż 3 miesiące od deklaracji, w przypadkach z art. 75 § 3) program
nie zna i jego terminu nie wylicza.

Oprocentowanie (art. 78 § 1 OP) to odsetki za zwłokę, a nie kwota z tego modułu.
Odsetek nie ma, gdy nadpłata nie przekracza dwukrotności kosztów upomnienia (art. 78 § 2 OP).
"""

from __future__ import annotations

import calendar
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.zlozenia.model import WARUNEK_JPK

__all__ = ["Nadplata", "pozycje"]

#: Dzień miesiąca następującego po okresie, do którego składa się deklarację VAT (art. 99 ust. 1 VAT).
_DZIEN_DEKLARACJI_VAT = 25


@dataclass(frozen=True)
class Nadplata:
    okres: str
    #: Złożenie korekty deklaracji (data z potwierdzenia).
    korekta_zlozona: date
    #: Złożenie deklaracji pierwotnej.
    pierwotna_zlozona: date
    #: `None`, gdy nie da się ustalić kwoty (brak deklaracji po korekcie w bazie).
    kwota: Decimal | None
    #: `None` razem z `kwota`: bez kwoty nie ma terminu do pokazania.
    termin: date | None
    opis: str


def _dodaj_miesiace(dzien: date, miesiace: int) -> date:
    """Arytmetyka miesięczna z art. 12 § 3 OP: ten sam dzień w miesiącu docelowym, a gdy go
    tam nie ma, ostatni dzień tego miesiąca."""
    indeks = dzien.year * 12 + dzien.month - 1 + miesiace
    rok, miesiac = divmod(indeks, 12)
    miesiac += 1
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def _termin_deklaracji(okres: str) -> date:
    """Ostatni dzień składania deklaracji VAT za `okres` ('RRRR-MM'), przesunięty na dzień roboczy."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return przesun_na_dzien_roboczy(date(rok, miesiac, _DZIEN_DEKLARACJI_VAT))


def _nowe_zasady_zwrotu(korekta: date) -> bool:
    """Czy korekta po terminie ma termin z art. 77 § 1 pkt 6 lit. a OP w brzmieniu z 1.10.2026.
    Korekta złożona wcześniej zostaje przy dotychczasowym terminie (art. 22 ustawy z 29.05.2026)."""
    return rejestr_regul.obowiazuje_klucz(rejestr_regul.ZWROT_NADPLATY_MIESIECY_KOREKTA, korekta)


def _podstawa_zwrotu(korekta: date, okres: str) -> str:
    """Punkt art. 77 OP, z którego wynika termin zwrotu: § 2 pkt 3 dla korekty złożonej przed
    upływem terminu na deklarację (a przed 1.10.2026 także po nim), od 1.10.2026 § 1 pkt 6 lit. a
    po terminie. Pkt 1 dotyczy zmiany decyzji, a tu nadpłata wynika z deklaracji."""
    if korekta <= _termin_deklaracji(okres):
        return "art. 77 § 2 pkt 3 OP: 3 miesiące od korekty"
    if not _nowe_zasady_zwrotu(korekta):
        return (
            "art. 77 § 2 pkt 3 OP: 3 miesiące od korekty, dotychczasowe przepisy (art. 22 ustawy "
            "Dz.U. 2026 poz. 846)"
        )
    return (
        "art. 77 § 1 pkt 6 lit. a OP: 2 miesiące od korekty, nie wcześniej niż 3 miesiące "
        "od deklaracji pierwotnej"
    )


def _termin_zwrotu(korekta: date, pierwotna: date, okres: str) -> date:
    mies_zlozenia = int(rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_MIESIECY_ZLOZENIA, korekta))
    if korekta <= _termin_deklaracji(okres) or not _nowe_zasady_zwrotu(korekta):
        return przesun_na_dzien_roboczy(_dodaj_miesiace(korekta, mies_zlozenia))
    mies_korekta = int(rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_MIESIECY_KOREKTA, korekta))
    najpozniejszy = max(
        _dodaj_miesiace(korekta, mies_korekta),
        _dodaj_miesiace(pierwotna, mies_zlozenia),
    )
    return przesun_na_dzien_roboczy(najpozniejszy)


def _kwota_zlozonej_korekty(
    conn: sqlite3.Connection, okres: str, zlozono: str, zrodlo_wiersza: str, kwota_zlozenia: str | None
) -> Decimal | None:
    """P_51 korekty, która poszła do urzędu, albo None. Wysyłka programu zapisuje P_51 przy wysyłce
    (`jpk_v7m_wysylka`, migracja 0294), a złożenie odnotowane ręcznie niesie kwotę w `zlozenie.kwota`."""
    if zrodlo_wiersza == "jpk":
        wiersz = conn.execute(
            "SELECT p_51_do_zaplaty FROM jpk_v7m_wysylka "
            "WHERE okres = ? AND srodowisko = 'prod' AND wyslano_ts = ? ORDER BY id DESC LIMIT 1",
            (okres, zlozono),
        ).fetchone()
        kwota = None if wiersz is None else wiersz[0]
    else:
        kwota = kwota_zlozenia
    if kwota is None:
        return None
    try:
        return Decimal(kwota)
    except InvalidOperation:
        return None


def pozycje(conn: sqlite3.Connection) -> tuple[Nadplata, ...]:
    """Nadpłaty z korekt JPK_V7M, po jednej na okres, który ma złożenie pierwotne i korektę.

    Złożenia czyta się z `v_zlozenie` (tylko wysyłki produkcyjne i zapisy ręczne), bez
    odrzuconych. Pozycja istnieje tylko wtedy, gdy wpłacono więcej niż wynosi deklaracja
    po korekcie. Gdy nadpłaty nie ma, nie ma pozycji, a gdy jest bez kwoty, pozycja mówi dlaczego."""
    wiersze = conn.execute(
        f"SELECT okres, zlozono, zrodlo_wiersza, kwota FROM v_zlozenie WHERE ({WARUNEK_JPK}) "
        "AND status != 'odrzucone' ORDER BY okres, zlozono"
    ).fetchall()
    po_okresie: dict[str, list[tuple[str, str, str | None]]] = {}
    for okres, zlozono, zrodlo_wiersza, kwota_zlozenia in wiersze:
        po_okresie.setdefault(okres, []).append((zlozono, zrodlo_wiersza, kwota_zlozenia))

    wynik: list[Nadplata] = []
    for okres, zlozenia in sorted(po_okresie.items()):
        if len(zlozenia) < 2:
            continue
        pierwotna = date.fromisoformat(zlozenia[0][0][:10])
        korekta_zlozono, zrodlo_korekty, kwota_zlozenia = zlozenia[-1]
        korekta = date.fromisoformat(korekta_zlozono[:10])
        if korekta <= pierwotna:
            continue
        kwota_korekty = _kwota_zlozonej_korekty(
            conn, okres, korekta_zlozono, zrodlo_korekty, kwota_zlozenia
        )
        if kwota_korekty is None:
            wynik.append(
                Nadplata(
                    okres=okres,
                    korekta_zlozona=korekta,
                    pierwotna_zlozona=pierwotna,
                    kwota=None,
                    termin=None,
                    opis=(
                        f"Korekta JPK_V7M za {okres} złożona {korekta:%d.%m.%Y}, ale nie wiadomo, jaka kwota "
                        "P_51 w niej poszła: wysyłka programu jej nie zapisała, a złożenie odnotowane poza "
                        "programem nie ma kwoty. Kwota i termin zwrotu (art. 77 § 1 OP) nieustalone."
                    ),
                )
            )
            continue
        # Należność po obniżeniu z art. 108d: wpłata P_51 pomniejszonej o S nie jest nadpłatą.
        nalezne = jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, kwota_korekty)
        wplacono = wplaty.sumy_po_okresach(
            conn, rodzaj=wplaty.RODZAJ_VAT, rok=int(okres[:4])
        ).get(okres, Decimal("0"))
        kwota = wplacono - nalezne
        if kwota <= 0:
            continue
        termin = _termin_zwrotu(korekta, pierwotna, okres)
        wynik.append(
            Nadplata(
                okres=okres,
                korekta_zlozona=korekta,
                pierwotna_zlozona=pierwotna,
                kwota=kwota,
                termin=termin,
                opis=(
                    f"Nadpłata VAT za {okres} z korekty złożonej {korekta:%d.%m.%Y}: wpłacono "
                    f"{wplacono} zł, deklaracja po korekcie {nalezne} zł. Zwrot do {termin:%d.%m.%Y} "
                    f"({_podstawa_zwrotu(korekta, okres)}). "
                    "Nadpłata podlega oprocentowaniu w wysokości odsetek za zwłokę (art. 78 § 1 OP), "
                    "chyba że nie przekracza dwukrotności kosztów upomnienia (art. 78 § 2 OP)."
                ),
            )
        )
    return tuple(wynik)


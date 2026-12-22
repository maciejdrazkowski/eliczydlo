"""Nadpłaty z korekt deklaracji VAT: pozycja zwrotu z terminem według art. 77 § 1 OP.

Nadpłata powstaje, gdy wpłacony VAT za okres przewyższa należność z deklaracji po korekcie
(`jpk_v7m_deklaracja.p_51_do_zaplaty`). Kwotę bierze się wyłącznie z tych dwóch miejsc.
Brak zapisanej deklaracji po korekcie daje pozycję bez kwoty z opisem, a nie zgadniętą kwotę.
Nieaktualne obniżenie z art. 108d daje pozycję bez kwoty tylko dla swojego okresu; pozostałe okresy liczą się normalnie.

Termin zwrotu (art. 77 § 2 pkt 3 OP i § 1 pkt 6 lit. a OP w brzmieniu z ustawy z 29.05.2026, Dz.U. 2026 poz. 846):
- korekta złożona do upływu terminu na deklarację: 3 miesiące od jej złożenia (§ 2 pkt 3);
- korekta po terminie złożona przed 1.10.2026: 3 miesiące od jej złożenia (§ 2 pkt 3, art. 22 tej ustawy);
- korekta po terminie złożona od 1.10.2026: 2 miesiące od jej złożenia. Dolnej granicy 3 miesięcy od deklaracji
  pierwotnej nie ma: § 1 pkt 6 lit. a odnosi ją tylko do zeznań i deklaracji z art. 73 § 2 OP, a deklaracji VAT
  tam nie ma (art. 73 § 2 wymienia zeznanie roczne PIT, deklarację akcyzową i deklarację o wpłatach z zysku).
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
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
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
    #: Pozycja bez kwoty przez nieaktualne obniżenie z art. 108d: naprawa to wpis obniżenia, nie deklaracja.
    obnizenie_nieaktualne: bool = False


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
        "art. 77 § 1 pkt 6 lit. a OP: 2 miesiące od korekty; dolnej granicy od deklaracji pierwotnej "
        "dla VAT nie ma (art. 73 § 2 OP)"
    )


def _termin_zwrotu(korekta: date, okres: str) -> date:
    """Termin zwrotu nadpłaty VAT z korekty. Po terminie od 1.10.2026 liczy się tylko od korekty: dolnej
    granicy od deklaracji pierwotnej art. 77 § 1 pkt 6 OP nie dotyczy VAT (zob. docstring modułu)."""
    mies_zlozenia = int(rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_MIESIECY_ZLOZENIA, korekta))
    if korekta <= _termin_deklaracji(okres) or not _nowe_zasady_zwrotu(korekta):
        return przesun_na_dzien_roboczy(_dodaj_miesiace(korekta, mies_zlozenia))
    mies_korekta = int(rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_MIESIECY_KOREKTA, korekta))
    return przesun_na_dzien_roboczy(_dodaj_miesiace(korekta, mies_korekta))


def pozycje(conn: sqlite3.Connection) -> tuple[Nadplata, ...]:
    """Nadpłaty z korekt JPK_V7M, po jednej na okres, który ma złożenie pierwotne i korektę.

    Złożenia czyta się z `v_zlozenie` (tylko wysyłki produkcyjne i zapisy ręczne), bez
    odrzuconych. Pozycja istnieje tylko wtedy, gdy wpłacono więcej niż wynosi deklaracja
    po korekcie. Gdy nadpłaty nie ma, nie ma pozycji, a gdy jest bez kwoty, pozycja mówi dlaczego."""
    wiersze = conn.execute(
        f"SELECT okres, zlozono FROM v_zlozenie WHERE ({WARUNEK_JPK}) "
        "AND status != 'odrzucone' ORDER BY okres, zlozono"
    ).fetchall()
    po_okresie: dict[str, list[date]] = {}
    for okres, zlozono in wiersze:
        po_okresie.setdefault(okres, []).append(date.fromisoformat(zlozono[:10]))

    wynik: list[Nadplata] = []
    for okres, daty in sorted(po_okresie.items()):
        if len(daty) < 2:
            continue
        pierwotna, korekta = daty[0], daty[-1]
        if korekta <= pierwotna:
            continue
        wiersz = conn.execute(
            "SELECT p_51_do_zaplaty FROM jpk_v7m_deklaracja WHERE okres = ?", (okres,)
        ).fetchone()
        if wiersz is None:
            wynik.append(
                Nadplata(
                    okres=okres,
                    korekta_zlozona=korekta,
                    pierwotna_zlozona=pierwotna,
                    kwota=None,
                    termin=None,
                    opis=(
                        f"Korekta JPK_V7M za {okres} złożona {korekta:%d.%m.%Y}, ale w bazie nie ma "
                        "deklaracji po korekcie, więc nie wiadomo, czy jest nadpłata. Kwota i termin "
                        "zwrotu (art. 77 § 1 OP) nieustalone."
                    ),
                )
            )
            continue
        # Należność po obniżeniu z art. 108d: wpłata P_51 pomniejszona o S nie jest nadpłatą.
        try:
            nalezne = jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, Decimal(wiersz[0]))
        except NieprawidloweDaneError as blad:
            if blad.kod != jpk_dane.KOD_OBNIZENIE_NIEAKTUALNE:
                raise
            # Odmowa dotyczy tego jednego okresu: jego nieaktualny wpis nie chowa nadpłat z innych okresów.
            wynik.append(
                Nadplata(
                    okres=okres,
                    korekta_zlozona=korekta,
                    pierwotna_zlozona=pierwotna,
                    kwota=None,
                    termin=None,
                    opis=f"Nadpłata VAT za {okres} nie jest policzona. {blad}",
                    obnizenie_nieaktualne=True,
                )
            )
            continue
        wplacono = wplaty.sumy_po_okresach(
            conn, rodzaj=wplaty.RODZAJ_VAT, rok=int(okres[:4])
        ).get(okres, Decimal("0"))
        kwota = wplacono - nalezne
        if kwota <= 0:
            continue
        termin = _termin_zwrotu(korekta, okres)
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


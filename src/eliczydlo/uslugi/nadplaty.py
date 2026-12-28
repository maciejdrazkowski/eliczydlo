"""Nadpłaty z korekt deklaracji VAT: pozycja zwrotu z terminem według art. 77 § 1 OP.

Nadpłata powstaje, gdy wpłacony VAT za okres przewyższa należność z deklaracji po korekcie.
Kwotę P_51 bierze się ze złożenia korekty, a nie z `jpk_v7m_deklaracja` ani `jpk_v7k_deklaracja`: te są
nadpisywane przy każdym generowaniu, także szkicu. Wysłany plik niesie P_51 w `jpk_v7m_wysylka` albo
`jpk_v7k_wysylka` (`p_51_do_zaplaty`), a złożenie odnotowane poza programem w `zlozenie.kwota`. Brak kwoty
daje pozycję bez kwoty z opisem, a nie zgadniętą kwotę.

JPK_V7K (podatnik kwartalny): deklaracja kwartalna jest w pliku za ostatni miesiąc kwartału (3, 6, 9, 12),
więc tylko złożenia tych miesięcy niosą P_51. Pozycja ma okres tego miesiąca, a wpłatę kwartału czyta się
za ten sam okres, tak jak `zaleglosci` (art. 103 ust. 2 ustawy o VAT: jedna wpłata za kwartał).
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
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.kwoty import formatuj_kwote, parsuj_kwote
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.podatki import rejestr_regul, wplaty
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy
from eliczydlo.zlozenia.model import WARUNEK_JPK, WARUNEK_JPK_V7K

__all__ = ["Nadplata", "pozycje"]

#: Dzień miesiąca następującego po okresie, do którego składa się deklarację VAT (art. 99 ust. 1 VAT).
_DZIEN_DEKLARACJI_VAT = 25
#: Okres złożenia z miesiącem `RRRR-MM`. Złożenie bez miesiąca (sam rok albo brak) nie mówi, za który kwartał jest.
_OKRES_MIESIECZNY = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class Nadplata:
    okres: str
    #: `JPK_V7M` albo `JPK_V7K`, z którego złożenia wzięła się pozycja.
    rodzaj: str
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
    #: Złożenia korekty z tego dnia podają różne kwoty P_51: naprawa to odrzucenie błędnego wpisu, a nie nowy wpis.
    kwota_sprzeczna: bool = False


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


def _kwota_zlozonej_korekty(
    conn: sqlite3.Connection,
    tabela: str,
    okres: str,
    zlozono: str,
    zrodlo_wiersza: str,
    kwota_zlozenia: str | None,
) -> Decimal | None:
    """P_51 korekty, która poszła do urzędu, albo None. Wysyłka programu zapisuje P_51 przy wysyłce
    (`jpk_v7m_wysylka`, migracja 0294; `jpk_v7k_wysylka`, migracja 0057), a złożenie odnotowane ręcznie
    niesie kwotę w `zlozenie.kwota`."""
    if zrodlo_wiersza == "jpk":
        wiersz = conn.execute(
            f"SELECT p_51_do_zaplaty FROM {tabela} "
            "WHERE okres = ? AND srodowisko = 'prod' AND wyslano_ts = ? ORDER BY id DESC LIMIT 1",
            (okres, zlozono),
        ).fetchone()
        kwota = None if wiersz is None else wiersz[0]
    else:
        kwota = kwota_zlozenia
    if kwota is None:
        return None
    # Złożenie ręczne może mieć kwotę z przecinkiem („800,00”), więc czyta się ją tak samo jak przy zapisie.
    try:
        return parsuj_kwote(kwota)
    except NieprawidloweDaneError:
        return None


def _dwie_wysylki_programu(zlozenia: list[tuple[str, str, str | None]]) -> bool:
    """Czy w grupie są co najmniej dwa różne znaczniki `zlozono` wysyłek programu (`zrodlo_wiersza == 'jpk'`)."""
    return len({zlozono for zlozono, zrodlo_wiersza, _ in zlozenia if zrodlo_wiersza == "jpk"}) >= 2


def _kwoty_z_dnia(
    conn: sqlite3.Connection,
    tabela: str,
    okres: str,
    zlozenia: list[tuple[str, str, str | None]],
    dzien: str,
) -> set[Decimal]:
    """Kwoty P_51 do rozstrzygnięcia z dnia `dzien`. Każda wysyłka programu ma w `zlozono` godzinę i zapisuje własną
    P_51. Gdy w dniu są dwie wysyłki programu, urząd dostał obie, ale kwotę do zwrotu niesie ostatnia według czasu
    wysłania: późniejsza korekta zastępuje wcześniejszą. Wpisy ręczne mają sam dzień, więc nie wiadomo, którą wysyłkę
    opisują; konflikt zgłasza się tylko wtedy, gdy różnią się od tej kwoty albo między sobą."""
    programowe: list[tuple[str, Decimal]] = []
    reczne: set[Decimal] = set()
    for zlozono, zrodlo_wiersza, kwota_zlozenia in zlozenia:
        if zlozono[:10] != dzien:
            continue
        kwota = _kwota_zlozonej_korekty(conn, tabela, okres, zlozono, zrodlo_wiersza, kwota_zlozenia)
        if kwota is None:
            continue
        if zrodlo_wiersza == "jpk":
            programowe.append((zlozono, kwota))
        else:
            reczne.add(kwota)
    if not programowe:
        return reczne
    ostatnia = max(programowe, key=lambda para: para[0])[1]
    return {ostatnia} | reczne


def _opis_bez_kwoty(rodzaj: str, okres_opis: str, korekta: date, kwoty: set[Decimal]) -> str:
    """Opis korekty, której kwoty nie da się ustalić. Różne kwoty z tego dnia mówią o tym wprost, bo wtedy
    program nie wybiera żadnej z nich."""
    if len(kwoty) > 1:
        lista = "; ".join(f"{formatuj_kwote(k)} zł" for k in sorted(kwoty))
        return (
            f"Korekta {rodzaj} za {okres_opis} złożona {korekta:%d.%m.%Y}, a złożenia z tego dnia podają różne "
            f"kwoty P_51 ({lista}). Nie wiadomo, która poszła do urzędu, więc kwota i termin zwrotu (art. 77 § 1 OP) "
            "są nieustalone. Odrzuć błędny wpis ręczny; wysyłki programu nie odrzuca się."
        )
    return (
        f"Korekta {rodzaj} za {okres_opis} złożona {korekta:%d.%m.%Y}, ale nie wiadomo, jaka kwota "
        "P_51 w niej poszła: wysyłka programu jej nie zapisała, a złożenie odnotowane poza "
        "programem nie ma kwoty. Kwota i termin zwrotu (art. 77 § 1 OP) nieustalone."
    )


#: Gałęzie złożeń z deklaracją VAT: rodzaj, warunek złożenia (`zlozenia.model`) i tabela wysyłek programu.
_RODZAJE = (
    ("JPK_V7M", WARUNEK_JPK, "jpk_v7m_wysylka"),
    ("JPK_V7K", WARUNEK_JPK_V7K, "jpk_v7k_wysylka"),
)
#: Miesiące, za które plik JPK_V7K niesie deklarację kwartalną (art. 99 ust. 2 ustawy o VAT).
_MIESIACE_KONCA_KWARTALU = (3, 6, 9, 12)


def _niesie_deklaracje(rodzaj: str, okres: str) -> bool:
    """Czy złożenie za `okres` niesie P_51: JPK_V7M zawsze, JPK_V7K tylko za ostatni miesiąc kwartału."""
    return rodzaj == "JPK_V7M" or int(okres[5:7]) in _MIESIACE_KONCA_KWARTALU


def _opis_okresu(rodzaj: str, okres: str) -> str:
    return okres if rodzaj == "JPK_V7M" else f"kwartał do {okres}"


def _nieznany_okres(rodzaj: str, okres: str, pierwotna: date, korekta: date) -> Nadplata:
    """Korekta, której złożenie nie ma okresu z miesiącem: nie wiadomo, za który kwartał albo miesiąc jest,
    więc nie ma ani kwoty, ani terminu. Pozycja mówi, czego brakuje, zamiast przerywać wyliczenie."""
    return Nadplata(
        okres=okres,
        rodzaj=rodzaj,
        korekta_zlozona=korekta,
        pierwotna_zlozona=pierwotna,
        kwota=None,
        termin=None,
        opis=(
            f"Korekta {rodzaj} złożona {korekta:%d.%m.%Y} bez okresu z miesiącem (w złożeniu: „{okres or 'brak'}”), "
            "więc nie wiadomo, za który okres jest ta korekta ani jaka kwota P_51 w niej poszła. Kwota i termin "
            "zwrotu (art. 77 § 1 OP) są nieustalone. Odnotuj z okresem RRRR-MM (miesiąc, za który jest deklaracja) "
            "złożenie pierwotne i korektę, a w korekcie kwotę P_51."
        ),
    )


def pozycje(conn: sqlite3.Connection) -> tuple[Nadplata, ...]:
    """Nadpłaty z korekt JPK_V7M i JPK_V7K, po jednej na okres, który ma złożenie pierwotne i korektę.

    Złożenia czyta się z `v_zlozenie` (tylko wysyłki produkcyjne i zapisy ręczne), bez
    odrzuconych. Pozycja istnieje tylko wtedy, gdy wpłacono więcej niż wynosi deklaracja
    po korekcie. Gdy nadpłaty nie ma, nie ma pozycji, a gdy jest bez kwoty, pozycja mówi dlaczego."""
    wynik: list[Nadplata] = []
    for rodzaj, warunek, tabela in _RODZAJE:
        wynik.extend(_pozycje_rodzaju(conn, rodzaj, warunek, tabela))
    return tuple(sorted(wynik, key=lambda n: n.okres))


def _pozycje_rodzaju(conn: sqlite3.Connection, rodzaj: str, warunek: str, tabela: str) -> list[Nadplata]:
    wiersze = conn.execute(
        f"SELECT okres, zlozono, zrodlo_wiersza, kwota FROM v_zlozenie WHERE ({warunek}) "
        "AND status != 'odrzucone' ORDER BY okres, zlozono"
    ).fetchall()
    po_okresie: dict[str, list[tuple[str, str, str | None]]] = {}
    # Dni, w które złożono deklarację z miesiącem za okres, który ten rodzaj niesie.
    dni_z_miesiacem: set[str] = set()
    for okres, zlozono, zrodlo_wiersza, kwota_zlozenia in wiersze:
        if okres is not None and _OKRES_MIESIECZNY.fullmatch(okres):
            if not _niesie_deklaracje(rodzaj, okres):
                continue
            dni_z_miesiacem.add(zlozono[:10])
        # Złożenie bez miesiąca (sam rok albo brak) idzie do grupy, której nie da się przypisać do kwartału.
        po_okresie.setdefault(okres or "", []).append((zlozono, zrodlo_wiersza, kwota_zlozenia))

    wynik: list[Nadplata] = []
    for okres, zlozenia in sorted(po_okresie.items()):
        # Grupa bez miesiąca, której każde złożenie ma już odpowiednik z miesiącem z tego samego dnia, została
        # zastąpiona przez te złożenia z miesiącem. Zgłaszanie jej nie miałoby już jak się zamknąć.
        if not _OKRES_MIESIECZNY.fullmatch(okres) and all(z[0][:10] in dni_z_miesiacem for z in zlozenia):
            continue
        if len(zlozenia) < 2:
            continue
        pierwotna = date.fromisoformat(zlozenia[0][0][:10])
        korekta_zlozono, _, _ = zlozenia[-1]
        korekta = date.fromisoformat(korekta_zlozono[:10])
        # Dwie wysyłki programu z tego samego dnia to korekta z godziną: porównanie samych dat by ją zgubiło.
        if korekta < pierwotna or (korekta == pierwotna and not _dwie_wysylki_programu(zlozenia)):
            continue
        if not _OKRES_MIESIECZNY.fullmatch(okres):
            wynik.append(_nieznany_okres(rodzaj, okres, pierwotna, korekta))
            continue
        # Kwota korekty to P_51 złożenia, które poszło do urzędu. Często są dwa złożenia z tego samego dnia: program z godziną
        # i ręczne z samym dniem. Program nie wybiera między różnymi kwotami z jednego dnia.
        kwoty = _kwoty_z_dnia(conn, tabela, okres, zlozenia, korekta_zlozono[:10])
        kwota_korekty = next(iter(kwoty)) if len(kwoty) == 1 else None
        okres_opis = _opis_okresu(rodzaj, okres)
        if kwota_korekty is None:
            wynik.append(
                Nadplata(
                    okres=okres,
                    rodzaj=rodzaj,
                    korekta_zlozona=korekta,
                    pierwotna_zlozona=pierwotna,
                    kwota=None,
                    termin=None,
                    opis=_opis_bez_kwoty(rodzaj, okres_opis, korekta, kwoty),
                    kwota_sprzeczna=len(kwoty) > 1,
                )
            )
            continue
        # Należność po obniżeniu z art. 108d: wpłata P_51 pomniejszona o S nie jest nadpłatą.
        try:
            nalezne = jpk_dane.nalezny_vat_po_obnizeniu(conn, okres, kwota_korekty)
        except NieprawidloweDaneError as blad:
            if blad.kod != jpk_dane.KOD_OBNIZENIE_NIEAKTUALNE:
                raise
            # Odmowa dotyczy tego jednego okresu: jego nieaktualny wpis nie chowa nadpłat z innych okresów.
            wynik.append(
                Nadplata(
                    okres=okres,
                    rodzaj=rodzaj,
                    korekta_zlozona=korekta,
                    pierwotna_zlozona=pierwotna,
                    kwota=None,
                    termin=None,
                    opis=f"Nadpłata VAT za {okres_opis} nie jest policzona. {blad}",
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
                rodzaj=rodzaj,
                korekta_zlozona=korekta,
                pierwotna_zlozona=pierwotna,
                kwota=kwota,
                termin=termin,
                opis=(
                    f"Nadpłata VAT za {okres_opis} z korekty złożonej {korekta:%d.%m.%Y}: wpłacono "
                    f"{wplacono} zł, deklaracja po korekcie {nalezne} zł. Zwrot do {termin:%d.%m.%Y} "
                    f"({_podstawa_zwrotu(korekta, okres)}). "
                    "Nadpłata podlega oprocentowaniu w wysokości odsetek za zwłokę (art. 78 § 1 OP), "
                    "chyba że nie przekracza dwukrotności kosztów upomnienia (art. 78 § 2 OP)."
                ),
            )
        )
    return wynik


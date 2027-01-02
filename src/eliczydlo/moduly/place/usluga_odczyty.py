"""Odczyty list płac dla innych modułów: nieobecności 331, podstawa wymiaru, zatrudnienie i średnia wypłata.

Czytają tylko listy czynne, czyli zatwierdzone i niezastąpione korektą. Zapisów tu nie ma.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from fractions import Fraction

from eliczydlo.moduly.place import baza_umowa
from eliczydlo.moduly.place.baza_lista import EWIDENCJA, LISTA, NIEOBECNOSC, POZYCJA, SKLADNIK
from eliczydlo.moduly.place.dane_lista import PozycjaZatwierdzona, Skladnik
from eliczydlo.moduly.place.dane_odczyty import (
    NieobecnoscRsa,
    WynagrodzenieMiesiaca,
    WynagrodzeniaMiesiaca,
    ZatrudnienieRoku,
)
from eliczydlo.moduly.place.dane_platnik import Wyplacajacy
from eliczydlo.moduly.place.dane_umowa import RodzajUmowy
from eliczydlo.moduly.place.usluga_lista import pozycje_zatwierdzone
from eliczydlo.moduly.place.usluga_umowy import umowa
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania
from eliczydlo.moduly.rdzen.usluga_ksiega_udzialow import udzialy_na_dzien
from eliczydlo.silnik.baza.odczyt import sql_do_wydruku
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Zaokraglenie, z_groszy, zaokraglij
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres, dzien_po, dzien_przed

_KOD_331 = "331"
_PRACA = RodzajUmowy.UMOWA_O_PRACE.name.lower()
_BRUTTO = Skladnik.BRUTTO.name.lower()
_ZMIENNE = Skladnik.ZMIENNE.name.lower()
# Składki ubezpieczonego, z których składa się podstawa. Brak którejkolwiek to brak kwoty z listy.
_SKLADKI_UBEZPIECZONEGO = (
    Skladnik.EMERYTALNA_UBEZPIECZONY.name.lower(),
    Skladnik.RENTOWA_UBEZPIECZONY.name.lower(),
    Skladnik.CHOROBOWA.name.lower(),
)
# Etat z umowy o pracę: osoba, pierwszy i ostatni dzień okna (ostatni `None` = bez końca), ułamek wymiaru.
type _Etat = tuple[int, date, date | None, Fraction]


def lata_z_wyplatami(k: Kontekst) -> tuple[int, ...]:
    """Lata, w których wypłacono czynną listę, rosnąco."""
    wiersze: list[tuple[int]] = k.conn.execute(
        f"SELECT DISTINCT CAST(substr(l.data_wyplaty, 1, 4) AS INTEGER) FROM {sql_do_wydruku(LISTA)} AS l ORDER BY 1"
    ).fetchall()
    return tuple(rok for (rok,) in wiersze)


def nieobecnosci_331(k: Kontekst, miesiac: Okres) -> tuple[NieobecnoscRsa, ...]:
    """Nieobecności 331 z list wypłaconych w miesiącu. Lista wypłacona w innym miesiącu wpada tam, gdzie jej wypłata."""
    wiersze: list[tuple[int, int, int, str, str, int, int]] = k.conn.execute(
        'SELECT n.id, p.osoba_id, n.umowa_placowa_id, n.od, n."do", n.liczba_dni, n.w_tym_kwota_gr '
        f"FROM {sql_do_wydruku(LISTA)} AS l "
        f"JOIN {NIEOBECNOSC} AS n ON n.lista_plac_id = l.id "
        f"JOIN {POZYCJA} AS p ON p.lista_plac_id = l.id AND p.umowa_placowa_id = n.umowa_placowa_id "
        "WHERE l.data_wyplaty BETWEEN ? AND ? AND n.kod_swiadczenia = ? ORDER BY l.data_wyplaty, n.id",
        (miesiac.od.isoformat(), miesiac.do.isoformat(), _KOD_331),
    ).fetchall()
    return tuple(
        NieobecnoscRsa(
            id=wiersz_id,
            osoba_id=osoba_id,
            umowa_placowa_id=umowa_id,
            kod=_KOD_331,
            okres=Okres(date.fromisoformat(od), date.fromisoformat(do)),
            # Nieobecność z listy płaci płatnik, bo lista jest jego dokumentem.
            wyplaca=Wyplacajacy.PLATNIK,
            dni=dni,
            kwota=z_groszy(grosze),
        )
        for wiersz_id, osoba_id, umowa_id, od, do, dni, grosze in wiersze
    )


def wynagrodzenia_do_podstawy(k: Kontekst, umowa_id: int, okres: Okres) -> tuple[WynagrodzenieMiesiaca, ...]:
    """Wynagrodzenie umowy za miesiące należności z okresu. Nieobecności 331 i ekwiwalent tu nie wchodzą."""
    wiersze: list[tuple[str, int, str | None, int | None]] = k.conn.execute(
        "SELECT l.miesiac_naleznosci, p.id, e.godziny_wymiaru, e.dni_wymiaru "
        f"FROM {sql_do_wydruku(LISTA)} AS l "
        f"JOIN {POZYCJA} AS p ON p.lista_plac_id = l.id "
        f"LEFT JOIN {EWIDENCJA} AS e ON e.lista_plac_id = l.id AND e.umowa_placowa_id = p.umowa_placowa_id "
        "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci BETWEEN ? AND ? "
        "ORDER BY l.miesiac_naleznosci, l.id, p.id",
        (umowa_id, _klucz(okres.od), _klucz(okres.do)),
    ).fetchall()
    skladniki = _skladniki_pozycji(k, umowa_id, okres)
    po_miesiacach: dict[str, list[tuple[int, str | None, int | None]]] = {}
    for klucz, pozycja_id, godziny, dni in wiersze:
        po_miesiacach.setdefault(klucz, []).append((pozycja_id, godziny, dni))

    wynik: list[WynagrodzenieMiesiaca] = []
    for klucz, grupa in po_miesiacach.items():
        stale = Decimal(0)
        zmienne = Decimal(0)
        ma_zmienne = False
        skladki = Decimal(0)
        for pozycja_id, _, _ in grupa:
            sk = skladniki.get(pozycja_id, {})
            brutto = sk.get(_BRUTTO)
            if brutto is None:
                raise ValueError(f"Pozycja {pozycja_id} nie ma składnika BRUTTO.")
            # Brak składnika ZMIENNE znaczy, że nie ma części zmiennej, więc w sumie liczy się jak zero.
            zmienne_gr = sk.get(_ZMIENNE, 0)
            stale += z_groszy(brutto - zmienne_gr)
            zmienne += z_groszy(zmienne_gr)
            ma_zmienne = ma_zmienne or _ZMIENNE in sk
            skladki += _skladki_ubezpieczonego(sk)
        # Godzina lub dzień bez wpisu ewidencji nie są znane, więc cały miesiąc ma wtedy `None`.
        godziny = (
            None
            if any(godziny is None for _, godziny, _ in grupa)
            else sum((Decimal(godziny) for _, godziny, _ in grupa if godziny is not None), Decimal(0))
        )
        dni_obowiazujace = (
            None
            if any(dni is None for _, _, dni in grupa)
            else sum(dni for _, _, dni in grupa if dni is not None)
        )
        wynik.append(
            WynagrodzenieMiesiaca(
                miesiac=_okres_miesiaca(klucz),
                stale=stale,
                zmienne=zmienne if ma_zmienne else None,
                skladki=skladki,
                godziny_obowiazujace=godziny,
                dni_obowiazujace=dni_obowiazujace,
            )
        )
    return tuple(wynik)


def miesiace_bez_listy(k: Kontekst, okres: Okres) -> tuple[Okres, ...]:
    """Pełne miesiące okresu, w których była umowa o pracę albo robocza lista, a zatwierdzonej listy brak.

    Miesiące zaczynające się po końcu działalności odpadają.
    """
    zaprzestanie = dzien_zaprzestania(k)
    okna_pracy = baza_umowa.okna_w_okresie(k.conn, okres, _PRACA)
    zatwierdzone: set[str] = {
        klucz
        for (klucz,) in k.conn.execute(
            f"SELECT DISTINCT l.miesiac_naleznosci FROM {sql_do_wydruku(LISTA)} AS l "
            "WHERE l.miesiac_naleznosci BETWEEN ? AND ?",
            (_klucz(okres.od), _klucz(okres.do)),
        ).fetchall()
    }
    robocze: set[str] = {
        klucz
        for (klucz,) in k.conn.execute(
            f"SELECT DISTINCT miesiac_naleznosci FROM {LISTA} "
            "WHERE zatwierdzono IS NULL AND miesiac_naleznosci BETWEEN ? AND ?",
            (_klucz(okres.od), _klucz(okres.do)),
        ).fetchall()
    }
    wynik: list[Okres] = []
    for czesc in okres.miesiace():
        miesiac = Okres.miesiac(czesc.od.year, czesc.od.month)
        if zaprzestanie is not None and miesiac.od > zaprzestanie:
            continue
        klucz = _klucz(miesiac.od)
        if klucz in zatwierdzone:
            continue
        if klucz in robocze or any(_nachodzi(okno, miesiac) for okno in okna_pracy):
            wynik.append(miesiac)
    return tuple(wynik)


def zatrudnienie_bez_wspolnikow(k: Kontekst, rok: Okres) -> ZatrudnienieRoku:
    """Etaty z umów o pracę bez wspólników w dniach okresu oraz wypłaty po miesiącach.

    Po dniu zakończenia działalności nie ma etatów, więc stan na koniec okresu jest wtedy zerem.
    """
    zaprzestanie = dzien_zaprzestania(k)
    etaty = _etaty_umow_o_prace(k, Okres(dzien_przed(rok.od), rok.do))
    dni_z_3, dni_z_1 = _dni_progow(k, rok, etaty, zaprzestanie)
    return ZatrudnienieRoku(
        dni_z_3_etatami=dni_z_3,
        dni_z_1_etatem=dni_z_1,
        etaty_na_koniec=_dziesietny(_etat_na_dzien(k, etaty, rok.do, zaprzestanie)),
        etaty_na_koniec_poprzedniego=_dziesietny(
            _etat_na_dzien(k, etaty, dzien_przed(rok.od), zaprzestanie)
        ),
        miesiace=_miesiace_wynagrodzen(k, rok),
    )


def srednie_wynagrodzenie(k: Kontekst, miesiac: Okres) -> Decimal:
    """Suma wypłat miesiąca, w których firma płaci PIT albo składki, podzielona przez liczbę osób, do grosza.

    Bez takich wypłat wynik to zero, a wołający traktuje to jako brak danych.
    """
    platne = [p for p in pozycje_zatwierdzone(k, miesiac) if _platnik(p)]
    if not platne:
        return Decimal(0)
    osoby = len({p.osoba_id for p in platne})
    return zaokraglij(_suma_wyplat(platne) / osoby, Zaokraglenie.GROSZ_OD_POLOWY)


def _skladniki_pozycji(k: Kontekst, umowa_id: int, okres: Okres) -> dict[int, dict[str, int]]:
    wiersze: list[tuple[int, str, int]] = k.conn.execute(
        f"SELECT s.pozycja_id, s.skladnik, s.kwota_gr FROM {SKLADNIK} AS s "
        f"JOIN {POZYCJA} AS p ON p.id = s.pozycja_id "
        f"JOIN {sql_do_wydruku(LISTA)} AS l ON l.id = p.lista_plac_id "
        "WHERE p.umowa_placowa_id = ? AND l.miesiac_naleznosci BETWEEN ? AND ?",
        (umowa_id, _klucz(okres.od), _klucz(okres.do)),
    ).fetchall()
    wynik: dict[int, dict[str, int]] = {}
    for pozycja_id, nazwa, grosze in wiersze:
        wynik.setdefault(pozycja_id, {})[nazwa] = grosze
    return wynik


def _skladki_ubezpieczonego(sk: dict[str, int]) -> Decimal:
    suma = 0
    for nazwa in _SKLADKI_UBEZPIECZONEGO:
        grosze = sk.get(nazwa)
        if grosze is None:
            raise Odmowa(
                "place.brak_kwoty_z_listy",
                "Starsza lista nie ma kwoty potrzebnej do obliczeń.",
                "Skoryguj tę listę i uzupełnij kwotę.",
                pole="umowa_id",
            )
        suma += grosze
    return z_groszy(suma)


def _etaty_umow_o_prace(k: Kontekst, okres: Okres) -> tuple[_Etat, ...]:
    wynik: list[_Etat] = []
    for okno in baza_umowa.okna_w_okresie(k.conn, okres, _PRACA):
        if okno.wymiar_licznik is None or okno.wymiar_mianownik is None:
            raise Odmowa(
                "place.brak_wymiaru",
                "Umowa o pracę nie ma wymiaru czasu pracy, więc nie wiadomo, ile etatu liczyć.",
                "Wpisz wymiar umowy.",
                pole="wymiar_licznik",
            )
        wynik.append(
            (
                okno.osoba_id,
                date.fromisoformat(okno.od),
                _data(okno.do),
                Fraction(okno.wymiar_licznik, okno.wymiar_mianownik),
            )
        )
    return tuple(wynik)


def _dni_progow(
    k: Kontekst, rok: Okres, etaty: tuple[_Etat, ...], zaprzestanie: date | None
) -> tuple[int, int]:
    """Liczba dni roku z sumą etatów co najmniej 3 i co najmniej 1.

    Granice okien umów dzielą rok na części. Udziały czyta się raz na początku każdej części.
    """
    koniec = rok.do if zaprzestanie is None else min(rok.do, zaprzestanie)
    if koniec < rok.od:
        return 0, 0
    starty = {rok.od}
    for _, od, do, _ in etaty:
        for zmiana in (od, None if do is None else dzien_po(do)):
            if zmiana is not None and rok.od < zmiana <= koniec:
                starty.add(zmiana)
    kolejne = sorted(starty)
    dni_z_3 = 0
    dni_z_1 = 0
    for indeks, poczatek in enumerate(kolejne):
        koniec_czesci = dzien_przed(kolejne[indeks + 1]) if indeks + 1 < len(kolejne) else koniec
        suma = _suma_etatow(etaty, _wylaczone_udzialowcy(k, poczatek), poczatek)
        dni = (koniec_czesci - poczatek).days + 1
        if suma >= 3:
            dni_z_3 += dni
        if suma >= 1:
            dni_z_1 += dni
    return dni_z_3, dni_z_1


def _etat_na_dzien(
    k: Kontekst, etaty: tuple[_Etat, ...], dzien: date, zaprzestanie: date | None
) -> Fraction:
    if zaprzestanie is not None and dzien > zaprzestanie:
        return Fraction(0)
    return _suma_etatow(etaty, _wylaczone_udzialowcy(k, dzien), dzien)


def _suma_etatow(etaty: tuple[_Etat, ...], wylaczone: frozenset[int], dzien: date) -> Fraction:
    suma = Fraction(0)
    for osoba_id, od, do, ulamek in etaty:
        if osoba_id in wylaczone:
            continue
        if od <= dzien and (do is None or dzien <= do):
            suma += ulamek
    return suma


def _wylaczone_udzialowcy(k: Kontekst, dzien: date) -> frozenset[int]:
    # Wspólnik z udziałem nie liczy się do zatrudnienia, więc jego etat pomija się w każdym dniu.
    return frozenset(stan.osoba_id for stan in udzialy_na_dzien(k, dzien) if stan.osoba_id is not None)


def _miesiace_wynagrodzen(k: Kontekst, rok: Okres) -> tuple[WynagrodzeniaMiesiaca, ...]:
    platne = [p for p in pozycje_zatwierdzone(k, rok) if _platnik(p)]
    wynik: list[WynagrodzeniaMiesiaca] = []
    for czesc in rok.miesiace():
        w_miesiacu = [
            p
            for p in platne
            if p.data_wyplaty.year == czesc.od.year and p.data_wyplaty.month == czesc.od.month
        ]
        rodzaje = [(p, _rodzaj(k, p)) for p in w_miesiacu]
        praca = [p for p, rodzaj in rodzaje if rodzaj is RodzajUmowy.UMOWA_O_PRACE]
        inne = [p for p, rodzaj in rodzaje if rodzaj is not RodzajUmowy.UMOWA_O_PRACE]
        wynik.append(
            WynagrodzeniaMiesiaca(
                pierwszy_dzien=czesc.od,
                wynagrodzenia_praca=_suma_wyplat(praca),
                wynagrodzenia_inne=_suma_wyplat(inne),
                osoby_praca=len({p.osoba_id for p in praca}),
                osoby_inne=len({p.osoba_id for p in inne}),
                osoby_razem=len({p.osoba_id for p in w_miesiacu}),
            )
        )
    return tuple(wynik)


def _rodzaj(k: Kontekst, p: PozycjaZatwierdzona) -> RodzajUmowy:
    # Pozycja przeniesiona nie ma rodzaju, więc bierze go z umowy.
    if p.rodzaj_umowy is not None:
        return p.rodzaj_umowy
    return umowa(k, p.umowa_id).rodzaj


def _platnik(p: PozycjaZatwierdzona) -> bool:
    return p.rodzaj_podatku is not None or any(
        skladka is not None
        for skladka in (
            p.emerytalna_platnik,
            p.rentowa_platnik,
            p.wypadkowa,
            p.fp_fs,
            p.fgsp,
            p.fep,
        )
    )


def _suma_wyplat(pozycje: list[PozycjaZatwierdzona]) -> Decimal:
    # Wypłata to wynagrodzenie razem z naturą, bez zasiłków i bez nieobecności 331.
    return sum(
        (p.wynagrodzenie_razem + (p.natura if p.natura is not None else Decimal(0)) for p in pozycje),
        Decimal(0),
    )


def _nachodzi(okno: baza_umowa.WierszOkna, miesiac: Okres) -> bool:
    od = date.fromisoformat(okno.od)
    do = _data(okno.do)
    return od <= miesiac.do and (do is None or do >= miesiac.od)


def _okres_miesiaca(klucz: str) -> Okres:
    return Okres.miesiac(int(klucz[:4]), int(klucz[5:7]))


def _klucz(dzien: date) -> str:
    # Miesiąc należności w bazie to tekst RRRR-MM, więc porównania idą po tekście.
    return f"{dzien.year:04d}-{dzien.month:02d}"


def _data(tekst: str | None) -> date | None:
    return None if tekst is None else date.fromisoformat(tekst)


def _dziesietny(ulamek: Fraction) -> Decimal:
    return Decimal(ulamek.numerator) / Decimal(ulamek.denominator)

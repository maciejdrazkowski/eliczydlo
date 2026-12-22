"""Odliczenia i korekty liczone z reguł ustawy o VAT, a nie z kwoty podanej przez człowieka.

Moduł nie czyta i nie pisze do bazy poza zasilaniem rejestru przez
`zasilanie_zakup_pojazdu`, które deleguje do `rejestr_vat.model`. Pozostałe
funkcje biorą dane zdarzenia i zwracają udział, kwotę, okres albo termin.
Brak danych wymaganych przez przepis to wyjątek, nie wartość domyślna."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from eliczydlo.podatki import rejestr_regul
from eliczydlo.rejestr_vat import model as rv
from eliczydlo.terminarz.model import przesun_na_dzien_roboczy

_ZERO = Decimal("0")
_JEDEN = Decimal("1")
_PROCENT = Decimal("100")
_GROSZ = Decimal("0.01")


def proporcja_art90(obrot_z_prawem: Decimal, obrot_calkowity: Decimal) -> Decimal:
    """Współczynnik odliczenia z art. 90 ust. 3 i 4 ustawy o VAT.

    Proporcja to obrót z prawem do odliczenia do obrotu ogółem, zaokrąglony
    w górę do pełnego procenta. Wynik zero oznacza brak prawa do odliczenia
    w tej proporcji, więc wołający wybiera wtedy „brak”, a nie 0 w zakresie
    częściowym."""
    if obrot_calkowity <= _ZERO:
        raise ValueError(
            "Obrót ogółem musi być dodatni, inaczej proporcja nie ma podstawy (art. 90 ust. 3)."
        )
    if obrot_z_prawem < _ZERO or obrot_z_prawem > obrot_calkowity:
        raise ValueError(
            "Obrót z prawem do odliczenia musi mieścić się w obrocie ogółem (art. 90 ust. 3)."
        )
    procent = (obrot_z_prawem * _PROCENT / obrot_calkowity).to_integral_value(
        rounding=ROUND_CEILING
    )
    return procent / _PROCENT


def udzial_pojazdu_art86a(
    *,
    przewoz_10_osob: bool,
    wylacznie_dzialalnosc: bool,
    ewidencja_przebiegu: bool,
    na_dzien: date,
    konstrukcja_wyklucza_prywatne: bool = False,
    odprzedaz_najem_bez_ewidencji: bool = False,
) -> Decimal:
    """Udział VAT do odliczenia z wydatku na pojazd (art. 86a ust. 1, 3, 4 i 5).

    Pełne odliczenie przysługuje pojazdowi przeznaczonemu konstrukcyjnie do
    przewozu co najmniej 10 osób łącznie z kierowcą, pojazdowi używanemu
    wyłącznie do działalności, a wyłączność potwierdza ewidencja przebiegu, pojazdowi,
    którego konstrukcja wyklucza użycie prywatne (ust. 4 pkt 2 i ust. 9), oraz pojazdowi przeznaczonemu
    wyłącznie do odprzedaży albo najmu bez ewidencji (ust. 5 pkt 1). Bez tych podstaw pozostaje
    połowa VAT."""
    if przewoz_10_osob:
        return _JEDEN
    if wylacznie_dzialalnosc and ewidencja_przebiegu:
        return _JEDEN
    if konstrukcja_wyklucza_prywatne or odprzedaz_najem_bez_ewidencji:
        return _JEDEN
    return rejestr_regul.wartosc(rejestr_regul.VAT_UDZIAL_POJAZDU_MIESZANEGO, na_dzien)


def termin_vat26(pierwszy_wydatek: date, *, data_wyslania_jpk: date | None = None) -> date:
    """Termin informacji VAT-26 o pojeździe (art. 86a ust. 12 ustawy o VAT).

    Informację składa się do 25. dnia miesiąca następującego po miesiącu
    pierwszego wydatku na pojazd, a gdy ten dzień wypada w sobotę, niedzielę
    albo święto, do najbliższego dnia roboczego (art. 115 ustawy Ordynacja
    podatkowa). Nie później niż w dniu przesłania JPK_V7 za miesiąc pierwszego
    wydatku, więc przy `data_wyslania_jpk` wcześniejszym niż ten termin liczy się
    dzień przesłania."""
    rok = pierwszy_wydatek.year
    miesiac = pierwszy_wydatek.month + 1
    if miesiac == 13:
        rok, miesiac = rok + 1, 1
    termin = przesun_na_dzien_roboczy(date(rok, miesiac, 25))
    if data_wyslania_jpk is not None and data_wyslania_jpk < termin:
        return data_wyslania_jpk
    return termin


def korekta_proporcji_ust10(
    proporcja: Decimal, nieodliczony_w_roku: Decimal, *, na_dzien: date
) -> Decimal | None:
    """Proporcja, którą art. 90 ust. 10 pozwala podatnikowi przyjąć zamiast wyliczonej.

    Pkt 1: proporcja powyżej 98 % i nieodliczony VAT w skali roku poniżej 10 000 zł
    daje prawo uznać ją za 100 %. Pkt 2: proporcja nie wyższa niż 2 % daje prawo
    uznać ją za 0 %. To prawo, a nie obowiązek, więc funkcja tylko podaje wartość,
    którą przepis dopuszcza, i `None`, gdy żadna nie dotyczy. Program jej sam nie
    stosuje."""
    prog_100 = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_PROPORCJI_100, na_dzien)
    prog_nieodliczonego = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_NIEODLICZONEGO_UST10, na_dzien)
    prog_0 = rejestr_regul.wartosc(rejestr_regul.VAT_PROG_PROPORCJI_0, na_dzien)
    if proporcja > prog_100 and nieodliczony_w_roku < prog_nieodliczonego:
        return _JEDEN
    if proporcja <= prog_0:
        return _ZERO
    return None


def korekty_art91_ust7a(
    *,
    wartosc_poczatkowa: Decimal,
    vat: Decimal,
    rok_oddania: int,
    lata: int,
    rok_zmiany: int,
) -> dict[str, Decimal]:
    """Korekty podatku naliczonego środka trwałego przy zmianie prawa do odliczenia
    z zera na pełne (art. 91 ust. 7a) albo przy zmianie proporcji z art. 90, użytej w roku oddania
    (art. 91 ust. 2 i 3 ustawy o VAT). Kwota do rozłożenia to VAT razy różnica odliczenia.

    `lata` to okres korekty z rejestru reguł: 5, a 10 dla nieruchomości. Okres liczy się od
    roku oddania do użytkowania, rok oddania jest pierwszym rokiem. Zmiana koryguje tylko lata
    okresu, które nie są wcześniejsze niż rok zmiany; po końcu okresu korekty nie ma nic.
    Roczna korekta to jedna `lata`-ta VAT, a każda rata idzie do deklaracji za pierwszy okres roku
    następnego, więc kluczem wyniku jest `'RRRR-01'`. Ostatni rok okresu bierze resztę po
    zaokrągleniu, żeby cały harmonogram sumował się do VAT, a częściowy harmonogram po
    zmianie jest jego podzbiorem. Wartość początkowa równa progowi albo niższa nie daje korekty.

    Zmiana przed rokiem oddania nie jest w okresie korekty z ust. 2, bo ten okres dopiero się
    zaczyna. Taka zmiana to ust. 7d (jednorazowa korekta w deklaracji za okres zmiany), której ta
    funkcja nie liczy, więc odmawia."""
    if rok_zmiany < rok_oddania:
        raise ValueError(
            f"Zmiana z {rok_zmiany} przed oddaniem do użytkowania ({rok_oddania}) nie jest korektą "
            "z art. 91 ust. 7a: okres korekty z ust. 2 liczy się od roku oddania. To korekta z "
            "art. 91 ust. 7d ustawy o VAT, której program nie liczy."
        )
    prog = rejestr_regul.wartosc(
        rejestr_regul.VAT_PROG_KORYGOWANIA_SRODKA, date(rok_oddania, 1, 1)
    )
    if wartosc_poczatkowa <= prog or vat <= _ZERO:
        return {}
    rata = (vat / lata).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    koniec_okresu = rok_oddania + lata
    wynik: dict[str, Decimal] = {}
    pozostalo = vat
    for rok in range(rok_oddania, koniec_okresu):
        kwota = rata if rok < koniec_okresu - 1 else pozostalo
        pozostalo -= kwota
        if rok >= rok_zmiany:
            wynik[f"{rok + 1:04d}-01"] = kwota
    return wynik


def ostatni_okres_korekty_7c(okres_oddania: str, *, kwartalny: bool, miesiecy: int) -> str:
    """Ostatni okres `'RRRR-MM'`, w którym zmiana jeszcze mieści się w terminie z art. 91 ust. 7c.

    Termin liczy się od końca okresu rozliczeniowego oddania do użytkowania: u podatnika
    miesięcznego to miesiąc oddania, u kwartalnego koniec kwartału, w którym ten miesiąc wypada.
    Po `miesiecy` miesiącach od tego końca korekty już nie ma, więc zmiana w miesiącu, który jest
    tym ostatnim, mieści się jeszcze w terminie, a w następnym nie."""
    rok, miesiac = int(okres_oddania[:4]), int(okres_oddania[5:7])
    if kwartalny:
        miesiac = (miesiac - 1) // 3 * 3 + 3
    indeks = rok * 12 + (miesiac - 1) + miesiecy
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def okres_ulgi_zle_dlugi(termin_platnosci: date) -> str:
    """Okres `'RRRR-MM'`, w którym wierzyciel koryguje podatek należny z ulgi na złe
    długi (art. 89a ust. 1 ustawy o VAT): miesiąc, w którym upłynęło 90 dni od
    terminu płatności."""
    dni = int(rejestr_regul.wartosc(rejestr_regul.VAT_DNI_ULGI_ZLE_DLUGI, termin_platnosci))
    dzien = termin_platnosci + timedelta(days=dni)
    return f"{dzien.year:04d}-{dzien.month:02d}"


def zasilanie_zakup_pojazdu(
    conn: sqlite3.Connection,
    faktura_zakupu_id: int,
    *,
    przewoz_10_osob: bool,
    wylacznie_dzialalnosc: bool,
    ewidencja_przebiegu: bool,
    na_dzien: date,
    srodek_trwaly: bool = False,
    konstrukcja_wyklucza_prywatne: bool = False,
    odprzedaz_najem_bez_ewidencji: bool = False,
) -> int | None:
    """Zasila `rejestr_vat_zakup` fakturą za pojazd: udział z art. 86a wpisuje się
    jako prawo do odliczenia i proporcja, zamiast kwoty podanej ręcznie."""
    udzial = udzial_pojazdu_art86a(
        przewoz_10_osob=przewoz_10_osob,
        wylacznie_dzialalnosc=wylacznie_dzialalnosc,
        ewidencja_przebiegu=ewidencja_przebiegu,
        na_dzien=na_dzien,
        konstrukcja_wyklucza_prywatne=konstrukcja_wyklucza_prywatne,
        odprzedaz_najem_bez_ewidencji=odprzedaz_najem_bez_ewidencji,
    )
    if udzial == _JEDEN:
        return rv.zasilanie_zakup(
            conn, faktura_zakupu_id, prawo_do_odliczenia="pelne", srodek_trwaly=srodek_trwaly
        )
    # Połowa VAT z pojazdu (art. 86a ust. 1) nie jest proporcją z art. 90: źródło zapisuje się jawnie (migracja 0407),
    # żeby korekta roczna art. 91 ust. 1 go nie liczyła jak proporcji roku.
    return rv.zasilanie_zakup(
        conn,
        faktura_zakupu_id,
        prawo_do_odliczenia="czesciowe",
        proporcja=udzial,
        srodek_trwaly=srodek_trwaly,
        podstawa_czesciowego="pojazd_86a",
    )

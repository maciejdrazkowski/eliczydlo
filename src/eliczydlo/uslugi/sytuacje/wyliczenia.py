"""Liczenia kart sytuacji: kwoty, odsetki, sumy, liczniki i terminy.

Każde liczydło zwraca `Wynik`. Brak danych daje wynik „nieznany” z powodem, nigdy zero. Odsetki są gotowe
z `uslugi.zaleglosci`, a funkcje z mnożnikiem idą przez ten sam rachunek co zaległości.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from eliczydlo.bledy import BladProgramuError
from eliczydlo.core.kwoty import formatuj_kwote_z_odstepem, parsuj_kwote
from eliczydlo.podatki import egzekucja as podatki_egzekucja
from eliczydlo.podatki import karty_sytuacji as ks
from eliczydlo.podatki import kary_skarbowe as podatki_kary
from eliczydlo.podatki import odsetki as podatki_odsetki
from eliczydlo.podatki import ordynacja_terminy
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import swieta as terminarz_swieta
from eliczydlo.uslugi import zaleglosci as uslugi_zaleglosci
from eliczydlo.uslugi.sytuacje.stan import Stan, dzien_okresu
from eliczydlo.uslugi.sytuacje.wykrywacze import Trafienie


@dataclass(frozen=True)
class Wynik:
    kwota: Decimal | None
    dzien: date | None
    liczba: int | None
    powod: str
    dopisek: str = ""


def _nieznane(powod: str) -> Wynik:
    return Wynik(None, None, None, powod)


def _data(tekst: str) -> date | None:
    """Data z odpowiedzi człowieka w formacie RRRR-MM-DD albo None, gdy to nie data albo rok spoza 1900–2999.

    Granica roku chroni przed datami, których kalendarz i przesunięcia o miesiące nie uniosą (9999-12-31 + 11 miesięcy)."""
    try:
        dzien = date.fromisoformat(tekst.strip())
    except ValueError:
        return None
    if not 1900 <= dzien.year <= 2999:
        return None
    return dzien


def kwota_sprawy(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    return Wynik(trafienie.kwota, None, None, "")


def odsetki(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    dzisiaj = stan.dzisiaj
    mnoznik = Decimal("1")
    if "mnoznik" in parametry:
        mnoznik = rejestr_regul.wartosc(parametry["mnoznik"], dzisiaj)
    if trafienie.powod_odsetek:
        return Wynik(None, None, None, trafienie.powod_odsetek, dopisek=NIE_WIADOMO)
    zaleglosc = trafienie.zaleglosc
    if zaleglosc is not None:
        if zaleglosc.odsetki_odmowa:
            return _nieznane(zaleglosc.odsetki_odmowa)
        if "mnoznik" in parametry:
            return Wynik(uslugi_zaleglosci.odsetki_z_mnoznikiem(zaleglosc, dzisiaj, mnoznik), None, None, "")
        if zaleglosc.odsetki is None:
            return _nieznane("Program nie zna kwoty, od której liczą się odsetki.")
        return Wynik(zaleglosc.odsetki, None, None, "")
    if "kwota_z" in parametry and "termin_z" in parametry:
        kwota_tekst = odpowiedzi.get(parametry["kwota_z"], "")
        termin_tekst = odpowiedzi.get(parametry["termin_z"], "")
        if not kwota_tekst or not termin_tekst:
            return _nieznane("Podaj kwotę i termin, wtedy policzymy odsetki.")
        termin = _data(termin_tekst)
        if termin is None:
            return _nieznane(f"Termin „{termin_tekst}” nie jest datą w formacie RRRR-MM-DD.")
        try:
            kwota = parsuj_kwote(kwota_tekst)
        except BladProgramuError as blad:
            return _nieznane(str(blad))
        return Wynik(podatki_odsetki.odsetki_od_kwoty(kwota, termin, dzisiaj, mnoznik=mnoznik), None, None, "")
    if trafienie.kwota == Decimal("0"):
        return Wynik(Decimal("0"), None, None, "")
    return _nieznane(trafienie.powod_kwoty or "Program nie zna kwoty, od której liczą się odsetki.")


def suma(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Suma składników. Dopisek sumy niesie dopiski składników bez powtórek; „najwyżej” idzie pierwsze, bo stoi przed kwotą."""
    razem = Decimal("0")
    dopiski: list[str] = []
    for nazwa in parametry["skladniki"].split(","):
        skladnik = wczesniej[nazwa]
        if skladnik.kwota is None:
            return Wynik(None, None, None, skladnik.powod, dopisek=skladnik.dopisek)
        razem += skladnik.kwota
        if skladnik.dopisek and skladnik.dopisek not in dopiski:
            dopiski.append(skladnik.dopisek)
    dopiski.sort(key=lambda dopisek: dopisek != _DOPISEK_PRZED_KWOTA)
    return Wynik(razem, None, None, "", dopisek="; ".join(dopiski))


def licznik_jpk(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Liczba kolejnych okresów bez złożenia JPK, w których leży trafienie. Liczy `uslugi.zaleglosci`: miesiące dla V7M,
    kwartały z deklaracją dla V7K. Gdy przylegający okres jest nieznany, liczba to „co najmniej”."""
    if trafienie.okres is None:
        return _nieznane("Brak okresu, za który liczyć okresy bez złożenia.")
    obowiazek = trafienie.klucz.split(":")[0]
    liczba, niepewna = uslugi_zaleglosci.kolejne_okresy_bez_jpk(stan.zaleglosci, obowiazek, trafienie.okres)
    if liczba == 0:
        return Wynik(None, None, 0, "Ten okres ma złożenie, więc nie liczy się do okresów bez JPK.")
    return Wynik(None, None, liczba, f"Kolejne okresy bez złożenia: {liczba}.", "co najmniej" if niepewna else "")


def termin(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Termin z dnia podanego przez człowieka (parametr `od`) albo termin trafienia."""
    if "od" in parametry:
        tekst = odpowiedzi.get(parametry["od"], "")
        if not tekst:
            return _nieznane("Podaj datę, od której liczymy termin.")
        od = _data(tekst)
        if od is None:
            return _nieznane(f"Data „{tekst}” nie jest datą w formacie RRRR-MM-DD.")
        dzien = ordynacja_terminy.termin_od(
            od,
            dni=int(parametry.get("dni", "0")),
            miesiace=int(parametry.get("miesiace", "0")),
            lata=int(parametry.get("lata", "0")),
            koniec_roku=parametry.get("koniec_roku") == "tak",
            roboczy=parametry.get("roboczy", "tak") == "tak",
        )
        return Wynik(None, dzien, None, "")
    if trafienie.termin is None:
        return _nieznane("Program nie zna terminu tej sytuacji.")
    return Wynik(None, trafienie.termin, None, "")


def wzor(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    return _nieznane(f"Program tej kwoty jeszcze nie liczy. Wzór: {parametry['wzor']}. Potrzebne dane: {parametry['dane']}.")


_GROSZ = Decimal("0.01")
_LICZBY_RAT = ("3", "6", "12")
_JDG = ("jdg_kpir", "jdg_ryczalt")
_FORMY_SPOLEK = ("sp_cywilna", "sp_zoo")
_POLA_KARY = frozenset(
    {"grzywna_od", "mandat_do", "prog_wykroczenia", "dobrowolnie_wykroczenie_od", "dobrowolnie_przestepstwo_od"}
)
_WIELE_TERMINOW = "Ta zaległość ma kilka terminów, więc program nie liczy tego jedną datą."
_POWOD_SANKCJI_JDG = (
    "Osobie fizycznej, która za ten sam czyn odpowiada z kodeksu karnego skarbowego, urząd nie ustala "
    "dodatkowego zobowiązania VAT. Możliwe są odsetki 150% i grzywna."
)
_DOPISEK_SPOLKA_PODWYZSZONA = (
    "Odsetek 150% nie stosuje się, gdy urząd ustala dodatkowe zobowiązanie VAT."
)


#: Przypadki z progiem 25 % i pięciokrotnością od należności (wspólna lista z rejestrem reguł).
_PRZYPADKI_Z_PROGIEM = rejestr_regul.PRZYPADKI_Z_PROGIEM_ART_56B


def _wielotranszowa(trafienie: Trafienie) -> bool:
    """Zaległość z kilkoma terminami: jednej daty nie da się przypisać, więc żadne liczenie z datą nie wchodzi."""
    return trafienie.zaleglosc is not None and len(trafienie.zaleglosc.transze) > 1


def _skladkowa(trafienie: Trafienie) -> bool:
    return trafienie.zaleglosc is not None and uslugi_zaleglosci.czy_skladkowy(trafienie.zaleglosc.obowiazek)


_DOPISEK_PRZED_KWOTA = "najwyżej"
_LATY_NAJPOZNIEJ_RATA = 10


def _powod_odsetek(trafienie: Trafienie) -> Wynik | None:
    """Zaległość, której odsetek program nie liczy jedną kwotą (raty z decyzji, wpłata po terminie): wynik nieznany z powodem."""
    if trafienie.powod_odsetek:
        return Wynik(None, None, None, trafienie.powod_odsetek, dopisek=NIE_WIADOMO)
    return None


def _termin_naliczania(trafienie: Trafienie) -> date | None:
    """Dzień, od którego liczą się odsetki: termin pierwszej transzy, a gdy transz nie ma, termin pozycji.

    Odsetki każdej transzy liczą się od jej własnego terminu (art. 53 § 4 OP), więc termin pozycji bywa za wczesny."""
    if trafienie.zaleglosc is not None and trafienie.zaleglosc.transze:
        return trafienie.zaleglosc.transze[0][0]
    return trafienie.termin


def _odsetki_zamkniete(trafienie: Trafienie, dzisiaj: date) -> Wynik | None:
    """Po dniu, do którego liczą się odsetki (art. 53a OP), program nie podaje dziennego kosztu ani planu rat."""
    zaleglosc = trafienie.zaleglosc
    if zaleglosc is None or zaleglosc.odsetki_do is None or zaleglosc.odsetki_do >= dzisiaj:
        return None
    return _nieznane(
        f"Odsetki liczą się do {zaleglosc.odsetki_do:%d.%m.%Y} (art. 53a OP). "
        "Od tego dnia program nie podaje dziennego kosztu ani planu rat."
    )


def _dzien_vat(stan: Stan, trafienie: Trafienie) -> date:
    """Dzień, na który sprawdza się status VAT: koniec okresu zaległości, a gdy go nie ma, termin, a na końcu dziś.

    Firma czynna w tamtym okresie zostaje przy tej sytuacji, nawet gdy dziś jest już zwolniona."""
    if trafienie.okres:
        return dzien_okresu(trafienie.okres, stan.dzisiaj)
    if trafienie.termin is not None:
        return trafienie.termin
    return stan.dzisiaj


def _powod_warunkow(warunki: podatki_kary.WarunkiPodwyzszonej, dzien: date) -> str:
    def stan_warunku(spelniony: bool) -> str:
        return "spełniony" if spelniony else "niespełniony"

    return (
        "Podwyższonej stawki nie ma. Sprawdzono dwa warunki z art. 56b pkt 2 Ordynacji. "
        f"Zaniżenie przekracza 25 % kwoty należnej ({formatuj_kwote_z_odstepem(warunki.procent_kwota)} zł): "
        f"{stan_warunku(warunki.procent_ok)}. "
        f"Zaniżenie przekracza pięciokrotność minimalnego wynagrodzenia z dnia {dzien:%d.%m.%Y} "
        f"({formatuj_kwote_z_odstepem(warunki.prog_kwota)} zł): {stan_warunku(warunki.prog_ok)}."
    )


def plan_rat(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Koszt planu rat: opłata za raty z odpowiedzi „Kiedy możesz zapłacić pierwszą ratę?” i „Na ile rat?”.

    Raty dzielą kwotę równo do grosza, ostatnia dostaje resztę, a terminy są od pierwszej raty co miesiąc.
    Odsetki biegną od terminu naliczania. Wynik to opłata prolongacyjna, a odsetki do wniosku i bez decyzji
    idą do dopisku jako szacunek."""
    powod = _powod_odsetek(trafienie)
    if powod is not None:
        return powod
    if _wielotranszowa(trafienie):
        return _nieznane(_WIELE_TERMINOW)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    termin = _termin_naliczania(trafienie)
    if termin is None:
        return _nieznane("Program nie zna terminu tej sytuacji.")
    zamkniete = _odsetki_zamkniete(trafienie, stan.dzisiaj)
    if zamkniete is not None:
        return zamkniete
    if trafienie.kwota <= 0:
        return Wynik(Decimal("0"), None, None, "", dopisek="Nie ma czego rozkładać na raty.")
    pierwsza_tekst = odpowiedzi.get("pierwsza_rata", "")
    liczba_tekst = odpowiedzi.get("liczba_rat", "")
    if not pierwsza_tekst or not liczba_tekst:
        return _nieznane("Podaj pierwszą ratę i liczbę rat, wtedy policzymy koszt.")
    pierwsza = _data(pierwsza_tekst)
    if pierwsza is None:
        return _nieznane(f"Pierwsza rata „{pierwsza_tekst}” nie jest datą w formacie RRRR-MM-DD.")
    if pierwsza < stan.dzisiaj:
        return _nieznane("Pierwsza rata nie może być wcześniej niż dziś.")
    najpozniej = ordynacja_terminy.dodaj_miesiace(stan.dzisiaj, _LATY_NAJPOZNIEJ_RATA * 12)
    if pierwsza > najpozniej:
        return _nieznane(f"Pierwsza rata nie może być później niż 10 lat od dziś, czyli {najpozniej:%d.%m.%Y}.")
    if liczba_tekst not in _LICZBY_RAT:
        return _nieznane("Liczba rat to 3, 6 albo 12.")
    liczba = int(liczba_tekst)
    kwota = trafienie.kwota
    kwota_raty = (kwota / liczba).quantize(_GROSZ, rounding=ROUND_HALF_UP)
    raty = tuple(
        (
            ordynacja_terminy.dodaj_miesiace(pierwsza, i),
            kwota_raty if i < liczba - 1 else kwota - kwota_raty * (liczba - 1),
        )
        for i in range(liczba)
    )
    koszt = podatki_odsetki.koszt_planu(kwota, termin, stan.dzisiaj, raty, skladki=_skladkowa(trafienie))
    dopisek = (
        f"Szacunek. Odsetki do wniosku: {formatuj_kwote_z_odstepem(koszt.odsetki_do_wniosku)} zł. "
        f"Odsetki bez decyzji: {formatuj_kwote_z_odstepem(koszt.bez_decyzji)} zł."
    )
    return Wynik(koszt.oplata, None, None, "", dopisek=dopisek)


def bez_odsetek_do(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Ostatni dzień, w którym odsetki od kwoty są jeszcze zerem (próg z rejestru), liczony od terminu naliczania."""
    powod = _powod_odsetek(trafienie)
    if powod is not None:
        return powod
    if _wielotranszowa(trafienie):
        return _nieznane(_WIELE_TERMINOW)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    termin = _termin_naliczania(trafienie)
    if termin is None:
        return _nieznane("Program nie zna terminu tej sytuacji.")
    if trafienie.kwota <= 0:
        return _nieznane("Nie ma kwoty, od której liczą się odsetki.")
    dzien = podatki_odsetki.ostatni_dzien_bez_odsetek(trafienie.kwota, termin, skladki=_skladkowa(trafienie))
    return Wynik(None, dzien, None, "")


def dzienny_koszt(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Koszt jednego dnia zwłoki od kwoty sprawy według stawki z dnia dzisiejszego, do grosza."""
    powod = _powod_odsetek(trafienie)
    if powod is not None:
        return powod
    if _wielotranszowa(trafienie):
        return _nieznane(_WIELE_TERMINOW)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    zamkniete = _odsetki_zamkniete(trafienie, stan.dzisiaj)
    if zamkniete is not None:
        return zamkniete
    return Wynik(podatki_odsetki.dzienny_koszt(trafienie.kwota, stan.dzisiaj), None, None, "")


def sankcja_vat(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Dodatkowe zobowiązanie VAT z art. 112b ust. 1. Spółka widzi najwyższą sankcję („najwyżej”).

    JDG nie ma kwoty: za ten sam czyn odpowiada z kodeksu karnego skarbowego, więc urząd nie ustala tej sankcji."""
    forma = stan.forma_na(stan.dzisiaj)
    if forma is None:
        return _nieznane("Program nie zna formy podmiotu, więc nie wie, czy urząd ustala dodatkowe zobowiązanie VAT.")
    if forma in _JDG:
        return _nieznane(_POWOD_SANKCJI_JDG)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    kwota = podatki_kary.najwyzsza_sankcja_vat(trafienie.kwota, "bez_korekty", stan.dzisiaj)
    return Wynik(kwota, None, None, "", dopisek=_DOPISEK_PRZED_KWOTA)


def podwyzszona_stawka(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Odsetki z mnożnikiem 1,5 (art. 56b Ordynacji) dla czynnego VAT. Parametr `przypadek` z karty mówi, który ustęp:
    przy `korekta` (pkt 2) próg 25 % i pięciokrotność minimalnego wynagrodzenia z dnia po terminie muszą być spełnione
    naraz. Przy `ujawnione_przez_organ` (pkt 1) ten sam rachunek progu, ale czytanie przepisu daje dwa wyniki, więc
    poniżej progu program nie podaje kwoty 150 % i opisuje spór. Przy `niezlozona_deklaracja` (pkt 3) progu nie ma.
    Należność z odpowiedzi jest potrzebna przy `korekta` i `ujawnione_przez_organ`.

    Dla spółki dopisek mówi, że 150 % się nie stosuje, gdy urząd ustala dodatkowe zobowiązanie VAT (art. 56ba Ordynacji)."""
    powod = _powod_odsetek(trafienie)
    if powod is not None:
        return powod
    if _wielotranszowa(trafienie):
        return _nieznane(_WIELE_TERMINOW)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    termin = _termin_naliczania(trafienie)
    if termin is None:
        return _nieznane("Program nie zna terminu tej sytuacji.")
    if stan.vat_na(_dzien_vat(stan, trafienie)) != "czynny":
        return _nieznane("Podwyższona stawka odsetek dotyczy tylko czynnego podatnika VAT.")
    przypadek = parametry.get("przypadek", "")
    if przypadek not in rejestr_regul.PRZYPADKI_ART_56B:
        return _nieznane("Nie wiadomo, który przypadek z art. 56b Ordynacji dotyczy tej sprawy.")
    if przypadek in _PRZYPADKI_Z_PROGIEM:
        odmowa = _progi_art_56b(trafienie.kwota, odpowiedzi, parametry, termin, przypadek, wczesniej)
        if odmowa is not None:
            return odmowa
    mnoznik = rejestr_regul.ODSETKI_PODWYZSZONE_ULAMEK
    if trafienie.zaleglosc is not None:
        wynik = odsetki(stan, trafienie, odpowiedzi, {"mnoznik": mnoznik}, wczesniej)
    else:
        kwota = podatki_odsetki.odsetki_od_kwoty(
            trafienie.kwota, termin, stan.dzisiaj, mnoznik=rejestr_regul.wartosc(mnoznik, stan.dzisiaj)
        )
        wynik = Wynik(kwota, None, None, "")
    if stan.forma_na(stan.dzisiaj) in _FORMY_SPOLEK and wynik.kwota is not None:
        wynik = replace(wynik, dopisek=_DOPISEK_SPOLKA_PODWYZSZONA)
    return wynik


def _progi_art_56b(
    kwota: Decimal,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    termin: date,
    przypadek: str,
    wczesniej: Mapping[str, Wynik],
) -> Wynik | None:
    """Sprawdza oba progi art. 56b pkt 2: zaniżenie ponad 25 % należnej i ponad pięciokrotność minimalnego wynagrodzenia
    z dnia po terminie. Zwraca wynik nieznany, a gdy oba progi są spełnione, `None`. `kwota` to kwota sprawy, którą
    wołający sprawdził jako znaną (brak kwoty kończy się wcześniej, nie tutaj)."""
    naleznosc_tekst = odpowiedzi.get(parametry["naleznosc_z"], "")
    if not naleznosc_tekst:
        return _nieznane("Podaj należność, wtedy sprawdzimy warunki podwyższonej stawki.")
    try:
        naleznosc = parsuj_kwote(naleznosc_tekst)
    except BladProgramuError as blad:
        return _nieznane(str(blad))
    if naleznosc <= 0:
        return _nieznane("Należność musi być większa od zera, wtedy sprawdzimy warunki podwyższonej stawki.")
    if naleznosc < kwota:
        return _nieznane("Zaniżenie nie może być większe niż należność. Popraw należność.")
    dzien_progu = termin + timedelta(days=1)
    warunki = podatki_kary.warunki_podwyzszonej(kwota, naleznosc, dzien_progu)
    if warunki.procent_ok and warunki.prog_ok:
        return None
    if przypadek == "korekta":
        return _nieznane(_powod_warunkow(warunki, dzien_progu))
    return _nieznane(_powod_sporu_ujawnione(warunki, dzien_progu, _odsetki_podstawowe(parametry, wczesniej)))


def _odsetki_podstawowe(parametry: Mapping[str, str], wczesniej: Mapping[str, Wynik]) -> Decimal | None:
    """Odsetki bez mnożnika z liczenia, którego nazwę karta podaje w `odsetki_podstawowe`. Gdy karta ich nie liczy, `None`."""
    nazwa = parametry.get("odsetki_podstawowe")
    if nazwa is None or nazwa not in wczesniej:
        return None
    return wczesniej[nazwa].kwota


def _powod_sporu_ujawnione(warunki: podatki_kary.WarunkiPodwyzszonej, dzien: date, podstawowe: Decimal | None) -> str:
    """Odmowa przy zaniżeniu ujawnionym przez organ: dwa odczytania art. 56b, progi z liczbami i brak kwoty 150 %.
    Gdy karta liczy odsetki podstawowe, zdanie podaje ich kwotę."""

    def stan_warunku(spelniony: bool) -> str:
        return "spełniony" if spelniony else "niespełniony"

    zdania = [
        "Nie wiadomo, czy odsetki wynoszą 150 %: przepis i komunikat MF różnie czytają próg dla zaniżenia "
        "ujawnionego przez organ.",
        "Według tekstu art. 56b próg 25 % i pięciokrotność stoją po pkt 2 (korekta), więc przy pkt 1 progu nie ma "
        "i 150 % mogłoby się należeć.",
        "Według komunikatu MF próg obowiązuje także tutaj: zaniżenie przekracza 25 % kwoty należnej "
        f"({formatuj_kwote_z_odstepem(warunki.procent_kwota)} zł): {stan_warunku(warunki.procent_ok)}; "
        f"pięciokrotność minimalnego wynagrodzenia z dnia {dzien:%d.%m.%Y} "
        f"({formatuj_kwote_z_odstepem(warunki.prog_kwota)} zł): {stan_warunku(warunki.prog_ok)}.",
        "Program nie podaje kwoty 150 %.",
    ]
    if podstawowe is not None:
        zdania.append(f"Odsetki podstawowe, bez mnożnika: {formatuj_kwote_z_odstepem(podstawowe)} zł.")
    return " ".join(zdania)


def kara(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Jedno widełki kary z minimalnego wynagrodzenia na dzień czynu (`dzien_z`), wybrane parametrem `pole`."""
    dzien = _data(odpowiedzi.get(parametry["dzien_z"], ""))
    if dzien is None:
        return _nieznane("Podaj dzień czynu, wtedy policzymy widełki kary.")
    pole = parametry["pole"]
    if pole not in _POLA_KARY:
        return _nieznane(f"Nie ma widełek kary „{pole}”.")
    return Wynik(getattr(podatki_kary.widelki_kary(dzien), pole), None, None, "")


def koszty_egzekucji(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Opłata manipulacyjna i egzekucyjna dla jednego tytułu wykonawczego (szacunek).

    Odsetki biorą się z wcześniejszego liczenia karty (`odsetki`), upomnienie z odpowiedzi, a `dobrowolnie` z
    parametru „tak” albo „nie”."""
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    odsetki_wynik = wczesniej[parametry["odsetki"]]
    if odsetki_wynik.kwota is None:
        return _nieznane(odsetki_wynik.powod or "Program nie zna odsetek.")
    upomnienie_tekst = odpowiedzi.get(parametry["upomnienie_z"], "")
    if not upomnienie_tekst:
        return _nieznane("Podaj koszt upomnienia (0, gdy go nie było), wtedy policzymy koszt egzekucji.")
    upomnienie = parsuj_kwote(upomnienie_tekst)
    dobrowolnie = parametry["dobrowolnie"]
    if dobrowolnie not in ("tak", "nie"):
        return _nieznane("Nie wiadomo, czy zapłata jest dobrowolna.")
    kwota = podatki_egzekucja.koszty_egzekucji(
        trafienie.kwota,
        odsetki_wynik.kwota,
        upomnienie,
        dobrowolnie=dobrowolnie == "tak",
        na_dzien=stan.dzisiaj,
    )
    return Wynik(kwota, None, None, "", dopisek="szacunek dla jednego tytułu wykonawczego")


def dni_robocze(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Dzień po n dniach roboczych od daty z odpowiedzi (`od_z`), bez przesunięcia kalendarzowego."""
    tekst = odpowiedzi.get(parametry["od_z"], "")
    if not tekst:
        return _nieznane("Podaj datę, od której liczymy dni robocze.")
    od = _data(tekst)
    if od is None:
        return _nieznane(f"Data „{tekst}” nie jest datą w formacie RRRR-MM-DD.")
    dni = int(parametry["dni"])
    if dni < 0:
        return _nieznane("Liczba dni roboczych nie może być ujemna.")
    return Wynik(None, terminarz_swieta.dzien_roboczy_numer(od, dni), None, "")


def odsetki_stale(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Odsetki od kwoty sprawy po stałej stopie między datami z odpowiedzi (`od_z`, `do_z`).

    Stopę bierze się z odpowiedzi (`stopa_z`, ułamek od 0 do 1, np. 0,08 dla 8 %) albo z karty (`stopa`). Stała
    stopa z umowy lub decyzji to nie rachunek zaległości: bez progu i bez okien stawki (`podatki.odsetki.odsetki_stale`)."""
    if _wielotranszowa(trafienie):
        return _nieznane(_WIELE_TERMINOW)
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    if "stopa_z" in parametry:
        stopa_tekst = odpowiedzi.get(parametry["stopa_z"], "").strip().replace(",", ".")
        if not stopa_tekst:
            return _nieznane("Podaj stopę odsetek z umowy albo decyzji, np. 0,08 dla 8 %.")
    else:
        stopa_tekst = parametry.get("stopa", "")
    try:
        stopa = Decimal(stopa_tekst)
    except InvalidOperation:
        return _nieznane(f"Stopa „{stopa_tekst}” nie jest liczbą.")
    if not stopa.is_finite() or stopa < 0 or stopa > 1:
        return _nieznane("Stopę podaje się jako ułamek od 0 do 1, np. 0,08 dla 8 %.")
    od_tekst = odpowiedzi.get(parametry["od_z"], "")
    do_tekst = odpowiedzi.get(parametry["do_z"], "")
    if not od_tekst or not do_tekst:
        return _nieznane("Podaj początek i koniec liczenia, wtedy policzymy odsetki.")
    od = _data(od_tekst)
    do = _data(do_tekst)
    if od is None or do is None:
        return _nieznane("Daty liczenia odsetek muszą być w formacie RRRR-MM-DD.")
    if do < od:
        return _nieznane("Koniec liczenia jest przed jego początkiem.")
    return Wynik(podatki_odsetki.odsetki_stale(trafienie.kwota, stopa, od, do), None, None, "")


def udzial(
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
    parametry: Mapping[str, str],
    wczesniej: Mapping[str, Wynik],
) -> Wynik:
    """Kwota sprawy razy ułamek z klucza rejestru (`klucz`), do grosza."""
    if trafienie.kwota is None:
        return _nieznane(trafienie.powod_kwoty or "Program nie zna tej kwoty.")
    ulamek = rejestr_regul.wartosc(parametry["klucz"], stan.dzisiaj)
    return Wynik((trafienie.kwota * ulamek).quantize(_GROSZ, rounding=ROUND_HALF_UP), None, None, "")


LICZYDLA: Mapping[
    str,
    Callable[[Stan, Trafienie, Mapping[str, str], Mapping[str, str], Mapping[str, Wynik]], Wynik],
] = {
    "kwota_sprawy": kwota_sprawy,
    "odsetki": odsetki,
    "suma": suma,
    "licznik_jpk": licznik_jpk,
    "termin": termin,
    "wzor": wzor,
    "plan_rat": plan_rat,
    "bez_odsetek_do": bez_odsetek_do,
    "dzienny_koszt": dzienny_koszt,
    "sankcja_vat": sankcja_vat,
    "podwyzszona_stawka": podwyzszona_stawka,
    "kara": kara,
    "koszty_egzekucji": koszty_egzekucji,
    "dni_robocze": dni_robocze,
    "odsetki_stale": odsetki_stale,
    "udzial": udzial,
}


def policz(
    karta: ks.Karta,
    stan: Stan,
    trafienie: Trafienie,
    odpowiedzi: Mapping[str, str],
) -> dict[str, Wynik]:
    """Wyniki wszystkich liczeń karty w jej kolejności. Odmowa programu staje się wynikiem nieznanym, także przy
    odmowie parsowania odpowiedzi (`NieprawidloweDaneError` to podklasa `BladProgramuError`)."""
    wyniki: dict[str, Wynik] = {}
    for liczenie in karta.liczenia:
        parametry = {**dict(liczenie.parametry), "wzor": liczenie.wzor, "dane": liczenie.dane}
        try:
            wyniki[liczenie.nazwa] = LICZYDLA[liczenie.rodzaj](stan, trafienie, odpowiedzi, parametry, wyniki)
        except BladProgramuError as blad:
            wyniki[liczenie.nazwa] = _nieznane(str(blad))
    return wyniki


def napis(wynik: Wynik, *, z_powodem: bool = False) -> str:
    """Wynik jako napis dla człowieka: kwota z „zł”, dzień dd.mm.rrrr, liczba.

    Dopisek „najwyżej” idzie przed kwotą, każdy inny dopisek (np. „szacunek”) po kwocie w nawiasie. Nieznane to
    „kwoty program nie zna”, z powodem, gdy `z_powodem`."""
    if wynik.kwota is not None:
        kwota = f"{formatuj_kwote_z_odstepem(wynik.kwota)} zł"
        if wynik.dopisek.startswith(_DOPISEK_PRZED_KWOTA):
            reszta = wynik.dopisek[len(_DOPISEK_PRZED_KWOTA):].lstrip("; ")
            tekst = f"{_DOPISEK_PRZED_KWOTA} {kwota}"
            return f"{tekst} ({reszta})" if reszta else tekst
        if wynik.dopisek:
            return f"{kwota} ({wynik.dopisek})"
        return kwota
    if wynik.dzien is not None:
        return wynik.dzien.strftime("%d.%m.%Y")
    if wynik.liczba is not None:
        return f"{wynik.dopisek} {wynik.liczba}".strip()
    if wynik.dopisek:
        return wynik.dopisek
    if z_powodem and wynik.powod:
        return f"kwoty program nie zna. {wynik.powod}"
    return "kwoty program nie zna"


NIE_WIADOMO = "nie wiadomo"

_SYMBOL = re.compile(r"\{(\w+)\}")


def wstaw(tekst: str, wyniki: Mapping[str, Wynik], stale: Mapping[str, str]) -> str:
    """Podstawia w tekście karty `{nazwę}`: najpierw wartości stałe (`okres`, `termin`, `dzis`), potem wyniki liczeń."""

    def podmien(dopasowanie: re.Match[str]) -> str:
        nazwa = dopasowanie.group(1)
        if nazwa in stale:
            return stale[nazwa]
        if nazwa in wyniki:
            return napis(wyniki[nazwa])
        return dopasowanie.group(0)

    return _SYMBOL.sub(podmien, tekst)

"""Generator XML zeznania PIT-36(32) wzór 3-1E: skala podatkowa z załącznikami PIT/B i PIT/D.

Kwoty pochodzą z `podatki.pit36_roczny.wylicz` (dochód i zaliczki podatnika)
oraz z danych małżonka wpisanych w programie (wspólne rozliczenie, art. 6 ust. 2
ustawy o PIT). Podatek liczy `obliczenia.zaliczka_narastajaco_calkowita_skala`
— ta sama funkcja i te same progi co roczna skala w `pit36_roczny`.

Wspólne rozliczenie (poz. 6 = 2): podstawa obu małżonków (poz. 292 = suma poz. 290
i 291) dzieli się na połowę, zaokrąglaną do pełnych złotych (poz. 295); podatek od
tej połowy mnoży się przez dwa (poz. 296), zgodnie z objaśnieniem wzoru.

Pozycje, których program nie obsługuje, zeznania nie tworzą (odmowa z kodem
`podatki.zeznanie_nieobslugiwane`), zamiast wpisywać zero:
* korekta remanentowa różna od zera,
* strata w roku albo odliczona strata z lat ubiegłych (poz. 206),
* składnik z PIT-11 podatnika (PIT/B wymaga przychodu i kosztów z PIT-11, a program
  ma tylko kwotę po składkach),
* zbycie składnika majątku w roku (PIT/B poz. 36–37 wymagają rozdzielenia),
* strata małżonka (poz. 142).

Pozycje wzoru, których program jeszcze nie wypełnia: odliczenia od podatku z
PIT/O (poz. 302–303), doliczenia i podatek zagraniczny (poz. 297–300), ulga na
dzieci (poz. 414–418) i pozostałe części zeznania.
"""

from __future__ import annotations

import functools
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from lxml import etree

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.podatki import obliczenia, pit36_roczny, rejestr_regul
from eliczydlo.podatki.pit36l_xml import ZaliczkaMiesiaca

NAMESPACE_PIT36 = "http://crd.gov.pl/wzor/2026/10/13/14405/"
NAMESPACE_PIT_B = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36/"
NAMESPACE_PIT_D = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITD/"
#: Typy danych wspólne (NIP, imię, data), `xsd:import` schematów wzoru.
NAMESPACE_ETD = "http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/"
PLIK_XSD = "PIT-36(32)_v3-1E_schemat.xsd"
ROK_WZORU = 2026

_GROSZ = Decimal("0.01")
_ZLOTY = Decimal("1")
_ZERO = Decimal("0")

#: Miesiąc -> (należna zaliczka, zapłacona zaliczka) w pozycjach podatnika.
#: Kolumny art. 30g (np. P_316) zostają puste, bo program ich nie prowadzi.
_POZ_ZALICZEK: dict[int, tuple[str, str]] = {
    1: ("P_310", "P_328"),
    2: ("P_311", "P_329"),
    3: ("P_312", "P_330"),
    4: ("P_313", "P_331"),
    5: ("P_314", "P_332"),
    6: ("P_315", "P_333"),
    7: ("P_334", "P_355"),
    8: ("P_335", "P_356"),
    9: ("P_336", "P_357"),
    10: ("P_337", "P_358"),
    11: ("P_338", "P_359"),
    12: ("P_339", "P_360"),
}


@dataclass(frozen=True)
class AdresPolski:
    wojewodztwo: str
    powiat: str
    gmina: str
    miejscowosc: str
    kod_pocztowy: str
    nr_domu: str
    ulica: str | None = None
    nr_lokalu: str | None = None


@dataclass(frozen=True)
class DanePodatnikaP36:
    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    adres: AdresPolski
    kod_urzedu: str


@dataclass(frozen=True)
class DaneMalzonkaP36:
    """Małżonek we wspólnym rozliczeniu: dane identyfikacyjne i dochód ze
    stosunku pracy (PIT-11). Adres małżonka jest taki sam jak podatnika
    (poz. 6 = 2), więc w zeznaniu go nie ma."""

    nip: str
    imie: str
    nazwisko: str
    data_urodzenia: date
    przychod: Decimal
    koszty: Decimal
    zaliczka_pobrana: Decimal


@dataclass(frozen=True)
class Obliczenie:
    """Wartości pozycji zeznania PIT-36(32) i PIT/B, bez zapisu do XML."""

    sposob_rozliczenia: int
    poz: dict[str, Decimal]
    podatek_do_zaplaty: Decimal
    nadplata: Decimal


def _whole(kwota: Decimal) -> Decimal:
    return kwota.quantize(_ZLOTY, rounding=ROUND_HALF_UP)


def podatek_skali(podstawa_pelna: Decimal, rok: int) -> Decimal:
    """Podatek od podstawy w pełnych złotych wg skali 12 % / 32 % (art. 27 ust. 1
    ustawy o PIT): progi i kwota zmniejszająca z rejestru reguł na 1 grudnia roku,
    ten sam dzień co w `pit36_roczny`."""
    dzien = date(rok, 12, 1)
    return obliczenia.zaliczka_narastajaco_calkowita_skala(
        podstawa_pelna,
        stawka_i=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_I, dzien),
        stawka_ii=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_STAWKA_II, dzien),
        prog=rejestr_regul.wartosc(rejestr_regul.PIT_SKALA_PROG, dzien),
        kwota_zmniejszajaca_roczna=rejestr_regul.wartosc(
            rejestr_regul.PIT_SKALA_KWOTA_ZMNIEJSZAJACA_ROCZNA, dzien
        ),
    )


def _odmowa(komunikat: str) -> PodatkiError:
    return PodatkiError(komunikat, kod="podatki.zeznanie_nieobslugiwane")


def wylicz(
    conn: sqlite3.Connection,
    rok: int,
    zaliczki: Sequence[ZaliczkaMiesiaca],
    *,
    malzonek: DaneMalzonkaP36 | None,
    rok_startu: int,
) -> Obliczenie:
    """Liczy wszystkie pozycje zeznania za `rok` dla podatnika i (opcjonalnie)
    małżonka we wspólnym rozliczeniu. Odmawia tam, gdzie program nie ma
    danych do wiarygodnego wypełnienia pozycji (patrz docstring modułu)."""
    dane = pit36_roczny.wylicz(conn, rok, rok_startu=rok_startu)
    if dane.korekta_remanentowa != _ZERO:
        raise _odmowa(
            f"Rok {rok} ma korektę remanentową {dane.korekta_remanentowa:+} zł. Program nie "
            "rozstrzyga, w której pozycji wykazać różnicę remanentów; "
            "złóż zeznanie ręcznie z wydruku `podatki pit36 --rok`."
        )
    if dane.dochod_roczny < _ZERO:
        raise _odmowa(
            f"Rok {rok} kończy się stratą {-dane.dochod_roczny} zł. Strata i jej rozliczanie "
            "w kolejnych latach nie mają pozycji w generatorze, złóż zeznanie ręcznie."
        )
    if dane.strata_odliczona != _ZERO:
        raise _odmowa(
            f"Rok {rok} odlicza stratę z lat ubiegłych {dane.strata_odliczona} zł (art. 9 ust. 3 "
            "ustawy o PIT). Generator tej pozycji (poz. 206) jeszcze nie obsługuje."
        )
    if dane.podstawa_z_pracy != _ZERO or dane.zaliczki_z_pracy != _ZERO:
        raise _odmowa(
            f"Rok {rok} ma dochód ze stosunku pracy z PIT-11 ({dane.podstawa_z_pracy} zł po składkach). "
            "PIT-36 wymaga przychodu i kosztów z PIT-11, a program ma tylko kwotę po składkach. "
            "Złóż zeznanie ręcznie z wydruku `podatki pit36 --rok`."
        )
    if malzonek is not None and malzonek.koszty > malzonek.przychod:
        raise _odmowa(
            "Koszty małżonka są większe od przychodu, a generator nie obsługuje straty małżonka "
            "(poz. 142). Złóż zeznanie ręcznie z wydruku `podatki pit36 --rok`."
        )

    przychod = dane.przychod_roczny
    koszty = dane.koszty_roczne
    dochod_podatnika = dane.dochod_dzialalnosci
    zaliczki_nalezne_podatnika = _whole_zaliczka(dane.zaliczki_nalezne_rocznie)
    for z in zaliczki:
        _whole_zaliczka(z.nalezna)
        _whole_zaliczka(z.zaplacona)
    if sum((z.nalezna for z in zaliczki), _ZERO) != dane.zaliczki_nalezne_rocznie:
        raise AssertionError("suma miesięcznych zaliczek należnych ≠ zaliczki za rok")

    if malzonek is not None:
        dochod_malzonka = malzonek.przychod - malzonek.koszty
        zaliczka_malzonka = _whole_zaliczka(malzonek.zaliczka_pobrana)
        sposob = 2
        podstawa = dochod_podatnika + dochod_malzonka
        podstawa_pelna = obliczenia.podstawa_skali(podstawa / 2)
    else:
        dochod_malzonka = _ZERO
        zaliczka_malzonka = _ZERO
        sposob = 1
        podstawa = dochod_podatnika
        podstawa_pelna = obliczenia.podstawa_skali(podstawa)

    podatek = podatek_skali(podstawa_pelna, rok) * (2 if sposob != 1 else 1)
    podatek_nalezny = _whole(podatek)

    suma_naleznych = zaliczki_nalezne_podatnika + zaliczka_malzonka
    zaplacone_podatnika = sum((z.zaplacona for z in zaliczki), _ZERO)
    wplaty = zaplacone_podatnika + zaliczka_malzonka
    roznica = podatek_nalezny - wplaty

    poz: dict[str, Decimal] = {
        "P_6": Decimal(sposob),
        "P_87": przychod,
        "P_88": koszty,
        "P_89": dochod_podatnika,
        "P_91": zaliczki_nalezne_podatnika,
        "P_135": przychod,
        "P_136": koszty,
        "P_137": dochod_podatnika,
        "P_138": zaliczki_nalezne_podatnika,
        "P_290": dochod_podatnika,
        "P_292": podstawa,
        "P_295": podstawa_pelna,
        "P_296": podatek,
        "P_301": podatek,
        "P_304": podatek,
        "P_306": podatek_nalezny,
        "P_307": suma_naleznych,
        "P_340": sum((z.nalezna for z in zaliczki), _ZERO),
        "P_361": zaplacone_podatnika,
        "P_418": _ZERO,
        "P_419": wplaty,
    }
    if malzonek is not None:
        poz |= {
            "P_139": malzonek.przychod,
            "P_140": malzonek.koszty,
            "P_141": dochod_malzonka,
            "P_143": zaliczka_malzonka,
            "P_197": malzonek.przychod,
            "P_198": malzonek.koszty,
            "P_199": dochod_malzonka,
            "P_200": zaliczka_malzonka,
            "P_291": dochod_malzonka,
        }
    # Wybór jednej z dwóch pozycji (wzór: P_308 albo P_309, P_433 albo P_435).
    if podatek_nalezny >= suma_naleznych:
        poz["P_308"] = podatek_nalezny - suma_naleznych
    else:
        poz["P_309"] = suma_naleznych - podatek_nalezny
    if roznica >= _ZERO:
        poz["P_433"] = roznica
    else:
        poz["P_435"] = -roznica

    for z in zaliczki:
        poz_nal, poz_zap = _POZ_ZALICZEK[z.miesiac]
        poz[poz_nal] = z.nalezna
        poz[poz_zap] = z.zaplacona

    return Obliczenie(
        sposob_rozliczenia=sposob,
        poz=poz,
        podatek_do_zaplaty=max(roznica, _ZERO),
        nadplata=max(-roznica, _ZERO),
    )


def _whole_zaliczka(kwota: Decimal) -> Decimal:
    """Zaliczka w pełnych złotych (TKwotaC). Grosze w zaliczce oznaczają błąd
    w danych, więc program nie zaokrągla jej po cichu."""
    if kwota != kwota.quantize(_ZLOTY):
        raise _odmowa(
            f"Zaliczka {kwota} zł ma grosze, a pozycja zeznania jest w pełnych złotych. "
            "Sprawdź wpis wpłaty (`podatki wplata lista`)."
        )
    return kwota.quantize(_ZLOTY)


def _tekst(kwota: Decimal, *, pelne_zlote: bool) -> str:
    if pelne_zlote:
        if kwota != kwota.quantize(_ZLOTY):
            raise AssertionError(f"{kwota}: pozycja w pełnych złotych ma grosze")
        return str(kwota.quantize(_ZLOTY))
    if kwota != kwota.quantize(_GROSZ):
        raise AssertionError(f"{kwota}: więcej niż dwa miejsca po przecinku")
    return f"{kwota.quantize(_GROSZ):.2f}"


_XSD_NS = "http://www.w3.org/2001/XMLSchema"


@functools.lru_cache(maxsize=4)
def _pozycje_wzoru(sciezka_xsd: Path) -> tuple[tuple[str, bool], ...]:
    """Pozycje `PozycjeSzczegolowe` wzoru w kolejności dokumentu, czyli w kolejności
    sekwencji, z flagą typu w pełnych złotych (`TKwotaCNieujemna`; reszta to grosze,
    `TKwota2Nieujemna`). Źródło prawdy to XSD, nie lista w kodzie."""
    drzewo = etree.parse(str(sciezka_xsd))
    (szczegoly,) = drzewo.xpath(
        "//xsd:element[@name='PozycjeSzczegolowe']", namespaces={"xsd": _XSD_NS}
    )
    pozycje: list[tuple[str, bool]] = []
    for e in szczegoly.iter(f"{{{_XSD_NS}}}element"):
        nazwa = e.get("name") or ""
        if nazwa.startswith("P_"):
            pozycje.append((nazwa, (e.get("type") or "").endswith("TKwotaCNieujemna")))
    return tuple(pozycje)


def buduj_xml(
    obl: Obliczenie,
    podatnik: DanePodatnikaP36,
    malzonek: DaneMalzonkaP36 | None,
    *,
    rok: int,
    katalog_xsd: Path,
) -> bytes:
    """XML zeznania PIT-36(32) z PIT/B i PIT/D, zwalidowany XSD PRZED zwróceniem.
    Deterministyczny: stała kolejność elementów, brak daty wytworzenia."""
    if rok != ROK_WZORU:
        raise PodatkiError(
            f"Wzór PIT-36(32) 3-1E obowiązuje od dochodów 2026 r., a zlecono rok {rok}. "
            "Brak wzoru dla tego roku, program nie zgaduje struktury.",
            kod="podatki.brak_wzoru_dla_roku",
        )
    ns = NAMESPACE_PIT36
    nsb = NAMESPACE_PIT_B
    nsd = NAMESPACE_PIT_D

    def el(parent: etree._Element, nazwa: str, tekst: str | None = None, *, przestrzen: str = ns, **atr: str) -> etree._Element:
        e = etree.SubElement(parent, f"{{{przestrzen}}}{nazwa}", **atr)
        if tekst is not None:
            e.text = tekst
        return e

    root = etree.Element(f"{{{ns}}}Deklaracja", nsmap={None: ns, "zb36": nsb, "zd": nsd})
    naglowek = el(root, "Naglowek")
    el(
        naglowek,
        "KodFormularza",
        "PIT-36",
        kodSystemowy="PIT-36 (32)",
        kodPodatku="PIT",
        rodzajZobowiazania="Z",
        wersjaSchemy="3-1E",
    )
    el(naglowek, "WariantFormularza", "32")
    el(naglowek, "CelZlozenia", "1", poz="P_10")
    el(naglowek, "Rok", str(rok))
    el(naglowek, "KodUrzedu", podatnik.kod_urzedu)

    podmiot1 = el(root, "Podmiot1", rola="Podatnik")
    osoba1 = el(podmiot1, "OsobaFizyczna")
    el(osoba1, "NIP", podatnik.nip)
    el(osoba1, "ImiePierwsze", podatnik.imie)
    el(osoba1, "Nazwisko", podatnik.nazwisko)
    el(osoba1, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), poz="P_14")
    adres = el(podmiot1, "AdresZamieszkania", rodzajAdresu="RAD")
    a = podatnik.adres
    pol = el(adres, "AdresPol")
    el(pol, "KodKraju", "PL")
    el(pol, "Wojewodztwo", a.wojewodztwo)
    el(pol, "Powiat", a.powiat)
    el(pol, "Gmina", a.gmina)
    if a.ulica:
        el(pol, "Ulica", a.ulica)
    el(pol, "NrDomu", a.nr_domu)
    if a.nr_lokalu:
        el(pol, "NrLokalu", a.nr_lokalu)
    el(pol, "Miejscowosc", a.miejscowosc)
    el(pol, "KodPocztowy", a.kod_pocztowy)

    if malzonek is not None:
        podmiot2 = el(root, "Podmiot2", rola="Małżonek")
        osoba2 = el(podmiot2, "OsobaFizyczna")
        el(osoba2, "NIP", malzonek.nip)
        el(osoba2, "ImiePierwsze", malzonek.imie)
        el(osoba2, "Nazwisko", malzonek.nazwisko)
        el(osoba2, "DataUrodzenia", malzonek.data_urodzenia.isoformat(), poz="P_26")

    poz = obl.poz
    pozycje = _pozycje_wzoru(katalog_xsd / PLIK_XSD)
    nieznane = set(poz) - {nazwa for nazwa, _ in pozycje}
    if nieznane:
        raise AssertionError(f"pozycje spoza wzoru {PLIK_XSD}: {sorted(nieznane)}")
    szczegoly = el(root, "PozycjeSzczegolowe")
    for nazwa, pelne_zlote in pozycje:
        if nazwa == "P_6":
            el(szczegoly, "P_6", str(obl.sposob_rozliczenia))
        elif nazwa in poz:
            el(szczegoly, nazwa, _tekst(poz[nazwa], pelne_zlote=pelne_zlote))

    # Oświadczenie (poz. 6 ust. 2a) i pouczenia: wzór przyjmuje wyłącznie wartość 1,
    # czyli potwierdzenie zapoznania się z treścią, nie zaznaczenie warunku.
    el(root, "Oswiadczenie", "1")
    el(root, "Pouczenia", "1")
    zalaczniki = el(root, "Zalaczniki")
    pitb = el(zalaczniki, "Zalacznik_PIT_B", przestrzen=nsb)
    nag_b = el(pitb, "Naglowek", przestrzen=nsb)
    el(nag_b, "KodFormularza", "PIT/B", przestrzen=nsb, kodSystemowy="PIT/B (23)", wersjaSchemy="1-0E")
    el(nag_b, "WariantFormularza", "23", przestrzen=nsb)
    podmiot_b = el(pitb, "Podmiot1", przestrzen=nsb)
    el(podmiot_b, "NIP", podatnik.nip, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "ImiePierwsze", podatnik.imie, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "Nazwisko", podatnik.nazwisko, przestrzen=NAMESPACE_ETD)
    el(podmiot_b, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), przestrzen=NAMESPACE_ETD)
    szcz_b = el(pitb, "PozycjeSzczegolowe", przestrzen=nsb)
    przychod_b = poz["P_135"]
    koszty_b = poz["P_136"]
    dochod_b = poz["P_137"]
    el(szcz_b, "P_7", _tekst(przychod_b, pelne_zlote=False), przestrzen=nsb)
    el(szcz_b, "P_8", _tekst(koszty_b, pelne_zlote=False), przestrzen=nsb)
    el(szcz_b, "P_9", _tekst(dochod_b, pelne_zlote=False), przestrzen=nsb)

    pitd = el(zalaczniki, "Zalacznik_PIT_D", przestrzen=nsd)
    nag_d = el(pitd, "Naglowek", przestrzen=nsd)
    el(nag_d, "KodFormularza", "PIT/D", przestrzen=nsd, kodSystemowy="PIT/D (31)", kodPodatku="PIT", wersjaSchemy="2-0E")
    el(nag_d, "WariantFormularza", "31", przestrzen=nsd)
    podmiot_d = el(pitd, "Podmiot1", przestrzen=nsd, rola="Podatnik")
    el(podmiot_d, "NIP", podatnik.nip, przestrzen=NAMESPACE_ETD)
    el(podmiot_d, "ImiePierwsze", podatnik.imie, przestrzen=NAMESPACE_ETD)
    el(podmiot_d, "Nazwisko", podatnik.nazwisko, przestrzen=NAMESPACE_ETD)
    el(podmiot_d, "DataUrodzenia", podatnik.data_urodzenia.isoformat(), przestrzen=NAMESPACE_ETD)
    szcz_d = el(pitd, "PozycjeSzczegolowe", przestrzen=nsd)
    for p in ("P_29", "P_30", "P_31"):
        el(szcz_d, p, "0.00", przestrzen=nsd)

    xml = etree.tostring(root, encoding="UTF-8")
    tresc = b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
    wynik = WalidatorXSD(katalog_xsd / PLIK_XSD).waliduj(tresc)
    if not wynik.ok:
        raise PodatkiError(
            f"XML zeznania PIT-36(32) za {rok} nie przechodzi schematu {PLIK_XSD}, plik nie powstał:\n  "
            + "\n  ".join(wynik.bledy[:10]),
            kod="podatki.zeznanie_niezgodne_z_schematem",
        )
    return tresc

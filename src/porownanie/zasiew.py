"""Zasiew firmy testowej starym programem: `config.toml`, `stara.sqlite` i kartoteki z `firmy/<id>/firma.toml`.

Uruchamia się interpreterem z venv STAREGO programu, z kopią pakietu `porownanie`, jak `stary`.
Etap `planuj` czyta tylko `firma.toml`, więc działa także bez starego drzewa. Braki danych i wartości,
których stary program nie przyjmuje, odmawiają przed pierwszym zapisem: nic nie powstaje na dysku.
Config, bazę, profile, kartoteki, wspólników, dokumenty i złożenia zakładają usługi starego programu, nie INSERT.
Cecha, której stary program nie zakłada, a reszta firmy się zakłada, trafia do `niezasiane`.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from eliczydlo.core.config import Konfiguracja
    from eliczydlo.core.kontekst import Kontekst
    from eliczydlo.podatki.cit import CzestotliwoscZaliczek, StatusPodatnika

FIRMY = Path(__file__).resolve().parent / "firmy"
PLIK_CONFIG = "config.toml"
PLIK_BAZY = "stara.sqlite"

#: Pierwsza cecha okresu na `config.toml [firma] forma_prawna` (`core/config.py` `FORMY_PRAWNE`, `RODZAJ_KSIEGI`).
FORMY_PRAWNE: dict[str, str] = {"JDG": "jdg", "SPOLKA_ZOO": "sp_zoo", "SPOLKA_CYWILNA": "sp_cywilna"}
#: Trzecia cecha okresu na formę opodatkowania profilu (`podatki/profil.py` `FORMY_OPODATKOWANIA`).
FORMY_OPODATKOWANIA: dict[str, str] = {"SKALA": "skala", "LINIOWY": "liniowy", "RYCZALT": "ryczalt"}
#: Formy wspólnika spółki cywilnej (`podatki/wspolnicy.py` `FORMY_OPODATKOWANIA`). Ryczałtu wspólnika program nie zna.
FORMY_WSPOLNIKA: tuple[str, ...] = ("liniowy", "skala")
#: Czwarta cecha okresu na status VAT (`podatki/status_vat.py` `STATUSY_VAT_SPOLKI`, `podatki/profil.py` `STATUSY_VAT`).
STATUSY_VAT: dict[str, str] = {"CZYNNY": "czynny", "ZWOLNIONY": "zwolniony"}
#: `config.toml [dzialalnosc] status_vat` zna tylko te dwie wartości (`core/config.py`, właściwość `status_vat`).
#: Zwolnienie żyje w kartotece, a config jest źródłem zapasowym, więc zwolnionemu wpisuje się „niezarejestrowany”.
STATUS_W_CONFIGU: dict[str, str] = {"czynny": "czynny", "zwolniony": "niezarejestrowany"}
#: Częstotliwości JPK i wpłat ryczałtu w starym programie (`podatki/profil.py` `CZESTOTLIWOSCI_JPK`, `WPLATY_RYCZALTU`).
CZESTOTLIWOSCI: tuple[str, ...] = ("miesieczna", "kwartalna")
#: Cechy CIT na status podatnika w kartotece CIT (`podatki/cit.py` `StatusPodatnika`, `migracja 0179` dla „ryczalt”).
#: CIT to zwykły podatek spółki, estoński (CIT_ESTONSKI) to status „ryczalt” (ryczałt od dochodów spółek).
STATUSY_CIT_CECHY: dict[str, tuple[str, ...]] = {"CIT": ("maly", "pozostaly"), "CIT_ESTONSKI": ("ryczalt",)}
#: Kartoteka CIT wymaga częstotliwości zaliczek (`podatki/cit.py` `CzestotliwoscZaliczek`).
CZESTOTLIWOSCI_CIT: tuple[str, ...] = ("miesieczna", "kwartalna")
#: Kartoteka statusu VAT spółki wymaga podstawy tekstem. Tu podstawą jest plik firmy, z którego zasiew czyta dane.
PODSTAWA_KARTOTEKI = "dane fikcyjne porównania, porownanie/firmy/{firma}/firma.toml"
#: Ewidencja przychodów ryczałtu w cechach firmy. Program jej nie zakłada: podatnik prowadzi ją sam.
CECHA_EWIDENCJI_RYCZALTU = "EWIDENCJA_RYCZALTU"
#: Odpowiedź o wyłączenia z art. 113 ust. 13, gdy ich nie ma (`podatki/profil.py` `wymagaj_odpowiedzi_art113`).
BRAK_WYLACZEN = "brak"
#: Katalog plików dokumentów obok bazy. Stary program liczy skrót i rozmiar z bajtów tego pliku.
KATALOG_DOKUMENTOW = "dokumenty"
#: Pola `[[dokument]]` w `firma.toml`: dane rejestru i plik z treścią, którą zasiew zapisuje do `dokumenty/`.
POLA_DOKUMENTU: tuple[str, ...] = (
    "rodzaj",
    "numer_dokumentu",
    "nazwa_pliku",
    "tresc",
    "kontrahent_nip",
    "data_dokumentu",
    "kwota_brutto",
    "zrodlo",
)
#: Zbiory `dokument` w starym programie (CHECK kolumn w `core/migrations/0026_kartoteki_i_historie.sql`).
RODZAJE_DOKUMENTU: tuple[str, ...] = ("faktura_sprzedazy", "faktura_zakupu", "wyciag_bankowy", "upo", "inny")
ZRODLA_DOKUMENTU: tuple[str, ...] = ("ksef", "wystawienie", "recznie", "import")
#: Pola `[[zlozenie]]` w `firma.toml`: fakt złożenia w urzędzie, który zasiew odnotowuje usługą starego programu.
POLA_ZLOZENIA: tuple[str, ...] = ("kanal", "rodzaj", "okres", "kwota", "zlozono", "status", "zrodlo")
#: Zbiory `zlozenie` w starym programie (`zlozenia/model.py` `KANALY`, `STATUSY`, `ZRODLA`).
KANALY_ZLOZENIA: tuple[str, ...] = ("zus_dra", "edeklaracje", "ceidg", "jpk_v7k", "inny")
STATUSY_ZLOZENIA: tuple[str, ...] = ("wyslane", "przyjete", "odrzucone")
ZRODLA_ZLOZENIA: tuple[str, ...] = ("program", "recznie")
_OKRES_MIESIAC = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
#: Kwota w zapisie starego programu: złotówki i dwie cyfry groszy, bez znaku plus i bez spacji.
_KWOTA = re.compile(r"\d+\.\d{2}")


class BrakDanychZasiewu(ValueError):
    """Zasiew nie startuje: brakuje danych albo stary program nie przyjmuje wartości z opisu firmy.

    Lista mówi, które pola `firma.toml` trzeba uzupełnić. Nic nie zapisano na dysku.
    """

    def __init__(self, firma: str, braki: tuple[str, ...]) -> None:
        self.braki = braki
        opis = "; ".join(braki)
        super().__init__(
            f"firma {firma}: zasiew odmówiony, nic nie zapisano: {opis}. "
            "Uzupełnij porownanie/firmy/<id>/firma.toml; zasiew nie wstawia wartości zastępczych."
        )


@dataclass(frozen=True, slots=True)
class Okres:
    od: date
    do: date | None
    forma_prawna: str
    cecha_opodatkowania: str
    vat: str


@dataclass(frozen=True, slots=True)
class Plan:
    okresy: tuple[Okres, ...]
    braki: tuple[str, ...]
    niezasiane: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Zasiew:
    config: Path
    baza: Path
    niezasiane: tuple[str, ...]


def wczytaj_firme(firma: str, katalog_firm: Path = FIRMY) -> dict[str, Any]:
    with (katalog_firm / firma / "firma.toml").open("rb") as plik:
        dane: dict[str, Any] = tomllib.load(plik)
    return dane


def _pole(dane: dict[str, Any], sekcja: str, klucz: str) -> Any:
    tabela = dane.get(sekcja)
    return tabela.get(klucz) if isinstance(tabela, dict) else None


def _wylaczenia(dane: dict[str, Any]) -> tuple[str, ...]:
    """Odpowiedź z `[vat] wylaczenia_art113`: „brak” daje pustą krotkę, inaczej rodzaje po przecinku."""
    surowe = str(_pole(dane, "vat", "wylaczenia_art113")).strip()
    if surowe == BRAK_WYLACZEN:
        return ()
    return tuple(rodzaj.strip() for rodzaj in surowe.split(","))


def planuj(firma: str, dane: dict[str, Any]) -> Plan:
    """Co zasiew zasieje i czego brakuje. Bez starego programu: odczyt samego `firma.toml`."""
    braki: list[str] = []
    niezasiane: list[str] = []
    okresy: list[Okres] = []
    for surowy in sorted(dane["okres"], key=lambda t: t["od"]):
        cechy: list[str] = surowy["cechy"]
        if len(cechy) != 4:
            braki.append(f"okres od {surowy['od']}: cechy to cztery nazwy, jest {len(cechy)}")
            continue
        forma = FORMY_PRAWNE.get(cechy[0])
        vat = STATUSY_VAT.get(cechy[3])
        if forma is None or vat is None:
            braki.append(f"okres od {surowy['od']}: cechy {cechy!r} poza zbiorem starego programu")
            continue
        okresy.append(Okres(surowy["od"], surowy.get("do"), forma, cechy[2], vat))
    if not okresy:
        return Plan((), tuple(braki) or ("firma bez okresów",), ())

    for poprzedni, nastepny in zip(okresy, okresy[1:]):
        if poprzedni.do is None or poprzedni.do + timedelta(days=1) != nastepny.od:
            braki.append(
                f"okresy od {poprzedni.od} i od {nastepny.od}: koniec okresu musi być dniem przed następnym"
            )
    if okresy[-1].do is not None:
        braki.append(f"ostatni okres od {okresy[-1].od} ma koniec, a zasiew zakłada okres otwarty")

    forma_prawna = okresy[0].forma_prawna
    if any(o.forma_prawna != forma_prawna for o in okresy):
        braki.append("zmiana formy prawnej w trakcie okresów")

    if forma_prawna == "jdg":
        _braki_jdg(dane, okresy, braki, niezasiane)
    elif forma_prawna == "sp_zoo":
        _braki_sp_zoo(dane, okresy, braki)
    else:
        _niezasiane_sp_cywilnej(okresy, niezasiane)
        for wspolnik in dane.get("wspolnik", []):
            if FORMY_OPODATKOWANIA.get(wspolnik["opodatkowanie"]) not in FORMY_WSPOLNIKA:
                braki.append(
                    f"wspólnik {wspolnik['id']} ({wspolnik['nazwa']}): forma {wspolnik['opodatkowanie']}, "
                    "stary program zna wspólnika tylko w formach liniowy i skala"
                )

    _braki_cit(dane, okresy, braki)
    _braki_dokumentow_i_zlozen(dane, okresy, braki)
    if any(t["cechy"][1] == CECHA_EWIDENCJI_RYCZALTU for t in dane["okres"]):
        niezasiane.append("ewidencja przychodów ryczałtu: prowadzona poza programem, zasiew zakłada tylko profil")

    return Plan(tuple(okresy), tuple(braki), tuple(niezasiane))


def _braki_jdg(dane: dict[str, Any], okresy: list[Okres], braki: list[str], niezasiane: list[str]) -> None:
    if not _pole(dane, "urzad", "adres"):
        braki.append("[urzad] adres: adres urzędu wymagany przez profil podatkowy")
    czestotliwosc = _pole(dane, "vat", "czestotliwosc_jpk")
    if czestotliwosc not in CZESTOTLIWOSCI:
        braki.append("[vat] czestotliwosc_jpk: częstotliwość JPK wymagana przez profil, opis jej nie podaje")
    metoda = _pole(dane, "vat", "metoda_kasowa")
    if czestotliwosc == "kwartalna" and not isinstance(metoda, bool):
        braki.append("[vat] metoda_kasowa: przy JPK kwartalnym profil wymaga odpowiedzi tak albo nie")
    if czestotliwosc == "miesieczna" and metoda is True:
        braki.append("[vat] metoda_kasowa = true przy JPK miesięcznym: program tego nie przyjmuje")
    if any(o.vat == "zwolniony" for o in okresy):
        wylaczenia = _pole(dane, "vat", "wylaczenia_art113")
        if not isinstance(wylaczenia, str) or not wylaczenia.strip():
            braki.append("[vat] wylaczenia_art113: zwolniony wymaga odpowiedzi z art. 113 ust. 13, opis jej nie podaje")
    for o in okresy:
        if o.cecha_opodatkowania not in FORMY_OPODATKOWANIA:
            braki.append(f"okres od {o.od}: cecha {o.cecha_opodatkowania!r} nie jest formą opodatkowania")
    if any(o.cecha_opodatkowania == "RYCZALT" for o in okresy):
        if _pole(dane, "ryczalt", "wplaty_ryczaltu") not in CZESTOTLIWOSCI:
            braki.append("[ryczalt] wplaty_ryczaltu: miesięczne albo kwartalne, opis firmy tego nie podaje")


def _braki_sp_zoo(dane: dict[str, Any], okresy: list[Okres], braki: list[str]) -> None:
    if not any(o.vat == "czynny" for o in okresy):
        return
    czestotliwosc = _pole(dane, "vat", "czestotliwosc_jpk")
    metoda = _pole(dane, "vat", "metoda_kasowa")
    if czestotliwosc not in CZESTOTLIWOSCI:
        braki.append("[vat] czestotliwosc_jpk: spółka czynna, opis jej nie podaje")
    if not isinstance(metoda, bool):
        braki.append("[vat] metoda_kasowa: spółka czynna, opis metody kasowej nie podaje")
    elif czestotliwosc == "miesieczna" and metoda:
        braki.append("[vat] metoda_kasowa = true przy JPK miesięcznym: metoda kasowa wymaga JPK kwartalnego")


def _niezasiane_sp_cywilnej(okresy: list[Okres], niezasiane: list[str]) -> None:
    # Spółka cywilna nie ma w starym kodzie profilu podatkowego: PIT płacą wspólnicy, a
    # `uslugi/podatki.py` (symbol „—”) traktuje spółkę cywilną jako brak profilu. Zasiew tego nie zakłada.
    if any(o.vat == "czynny" for o in okresy):
        niezasiane.append(
            "JPK i metoda kasowa spółki cywilnej: stary program nie ma dla niej profilu podatkowego ani pola w configu"
        )
    if any(o.vat == "zwolniony" for o in okresy):
        niezasiane.append("zwolnienie z VAT spółki cywilnej: config zna tylko czynny i niezarejestrowany, zasiane jako niezarejestrowany")


def _braki_cit(dane: dict[str, Any], okresy: list[Okres], braki: list[str]) -> None:
    cechy = sorted({o.cecha_opodatkowania for o in okresy} & set(STATUSY_CIT_CECHY))
    if not cechy:
        return
    status = _pole(dane, "cit", "status_podatnika")
    czestotliwosc = _pole(dane, "cit", "czestotliwosc_zaliczek")
    for cecha in cechy:
        dozwolone = STATUSY_CIT_CECHY[cecha]
        if status not in dozwolone:
            braki.append(f"[cit] status_podatnika: cecha {cecha} wymaga {' albo '.join(dozwolone)}, jest {status!r}")
    if czestotliwosc not in CZESTOTLIWOSCI_CIT:
        braki.append("[cit] czestotliwosc_zaliczek: miesięczna albo kwartalna, opis firmy tego nie podaje")
    elif status == "pozostaly" and czestotliwosc == "kwartalna":
        braki.append("[cit] czestotliwosc_zaliczek: pozostały podatnik CIT płaci miesięcznie, program odmawia kwartalnej")


def _wartosci(dane: dict[str, Any], vat_konfig: str) -> dict[tuple[str, str], str]:
    """Pola configu z sekcji firmy: ta sama sekcja i klucz co w `config.toml` starego programu."""
    wynik: dict[tuple[str, str], str] = {("sciezki", "baza_danych"): PLIK_BAZY}
    for sekcja in ("firma", "jpk", "podatnik", "spolka"):
        tabela = dane.get(sekcja, {})
        for klucz, wartosc in tabela.items():
            if isinstance(wartosc, date):
                wartosc = wartosc.isoformat()
            wynik[(sekcja, klucz)] = str(wartosc)
    wynik[("dzialalnosc", "status_vat")] = vat_konfig
    return wynik


def _podstaw(tekst: str, wartosci: dict[tuple[str, str], str]) -> str:
    """Wpisuje wartości w pola szablonu starego programu. Klucz, którego szablon nie ma, to błąd."""
    from eliczydlo.core import config as core_config

    sekcja = ""
    znalezione: set[tuple[str, str]] = set()
    wyjscie: list[str] = []
    for linia in tekst.split("\n"):
        naglowek = re.match(r"^\[([A-Za-z_.]+)\]\s*$", linia)
        if naglowek:
            sekcja = naglowek.group(1)
            wyjscie.append(linia)
            continue
        pole = re.match(r'^([a-z_0-9]+) = "[^"]*"(\s*#.*)?$', linia)
        if pole and (sekcja, pole.group(1)) in wartosci:
            klucz = (sekcja, pole.group(1))
            znalezione.add(klucz)
            komentarz = pole.group(2) or ""
            wyjscie.append(f'{klucz[1]} = "{core_config.ucieczka_toml(wartosci[klucz])}"{komentarz}')
            continue
        wyjscie.append(linia)
    nieznane = sorted(f"[{s}] {k}" for s, k in wartosci if (s, k) not in znalezione)
    if nieznane:
        raise ValueError(f"szablon starego programu nie ma pól: {', '.join(nieznane)}")
    return "\n".join(wyjscie)


def zasiej(firma: str, katalog: Path, katalog_firm: Path = FIRMY) -> Zasiew:
    """Zakłada config, bazę i kartoteki starego programu dla `firma` w pustym `katalog`."""
    dane = wczytaj_firme(firma, katalog_firm)
    # Firma spoza starego programu nie ma czego zasiewać, więc odmowa idzie przed importem starych usług.
    if dane.get("stary_program") is not True:
        raise ValueError(f"firma {firma} nie jest w starym programie (stary_program = false)")

    # Importy w funkcji: ten moduł ciągnie stare usługi, których drzewo nowe nie ma.
    from eliczydlo.core import config as core_config
    from eliczydlo.core import db, dziennik
    from eliczydlo.core.kontekst import Kontekst
    from eliczydlo.core.transakcja import transakcja
    from eliczydlo.podatki import urzedy as podatki_urzedy
    from eliczydlo.uslugi import inicjacja
    from eliczydlo.uslugi import podmiot as uslugi_podmiot
    from eliczydlo.uslugi import wejscie

    if (katalog / PLIK_CONFIG).exists() or (katalog / PLIK_BAZY).exists():
        raise ValueError(f"w {katalog} jest już {PLIK_CONFIG} albo {PLIK_BAZY}")
    plan = planuj(firma, dane)
    if plan.braki:
        raise BrakDanychZasiewu(firma, plan.braki)

    nip = inicjacja.normalizuj_nip(str(dane["nip"]))
    nazwa = str(dane["nazwa"])
    forma_prawna = plan.okresy[0].forma_prawna
    tekst = _podstaw(
        inicjacja.zbuduj_config(
            forma_prawna=forma_prawna,
            nazwa=nazwa,
            nip=nip,
            data_rozpoczecia=plan.okresy[0].od,
            sekrety_katalog="sekrety",
        ),
        _wartosci(dane, STATUS_W_CONFIGU[plan.okresy[-1].vat]),
    )
    # Braki configu i nazwa urzędu z wykazu liczy stary program na wczytanym configu, przed zapisem.
    braki_konfiguracji: list[str] = []
    nazwa_urzedu = ""
    kod = str(_pole(dane, "jpk", "kod_urzedu_skarbowego") or "")
    with tempfile.TemporaryDirectory() as tymczasowy:
        probny = Path(tymczasowy) / PLIK_CONFIG
        probny.write_text(tekst, encoding="utf-8", newline="\n")
        cfg_probny = core_config.wczytaj(sciezka_config=probny)
        braki_konfiguracji.extend(inicjacja.braki_konfiguracji(cfg_probny))
        if kod:
            wynik_urzedu = podatki_urzedy.znajdz(kod, wykaz=podatki_urzedy.wykaz_dla(cfg_probny))
            if not wynik_urzedu.znaleziono or wynik_urzedu.nazwa is None:
                braki_konfiguracji.append(f"[jpk] kod_urzedu_skarbowego {kod}: brak w wykazie urzędów")
            else:
                nazwa_urzedu = wynik_urzedu.nazwa
    if braki_konfiguracji:
        raise BrakDanychZasiewu(firma, tuple(braki_konfiguracji))

    katalog.mkdir(parents=True, exist_ok=True)
    plik_config = katalog / PLIK_CONFIG
    plik_config.write_text(tekst, encoding="utf-8", newline="\n")
    cfg = core_config.wczytaj(sciezka_config=plik_config)
    sciezka_bazy = cfg.sciezka("baza_danych")
    kontekst = Kontekst.nowy(entity_id=nip, source="test", reason=f"zasiew firmy {firma} starym programem")
    conn = db.polacz(sciezka_bazy)
    try:
        migracje = tuple(db.migruj(conn))
        uslugi_podmiot.zapewnij_podmiot(cfg, conn)
        with wejscie.operacja(conn, kontekst), transakcja(conn):
            dziennik.zapisz(
                conn,
                "podmiot.zalozony",
                "podmiot",
                dane_po={
                    "entity_id": nip,
                    "nazwa": nazwa,
                    "forma_prawna": forma_prawna,
                    "config": str(plik_config),
                    "migracje": len(migracje),
                },
            )
        if forma_prawna == "jdg":
            _profile(cfg, conn, kontekst, dane, plan.okresy, kod, nazwa_urzedu)
        elif forma_prawna == "sp_zoo":
            _kartoteka_spolki(cfg, conn, kontekst, firma, plan.okresy, dane)
            _cit(conn, kontekst, firma, plan.okresy, dane)
        else:
            _wspolnicy(cfg, conn, kontekst, dane)
        _dokumenty_i_zlozenia(conn, kontekst, katalog, dane)
    finally:
        conn.close()
    return Zasiew(plik_config, sciezka_bazy, plan.niezasiane)


def _braki_dokumentow_i_zlozen(dane: dict[str, Any], okresy: list[Okres], braki: list[str]) -> None:
    """Pola i zbiory `[[dokument]]` i `[[zlozenie]]`. Złożenie ma miesiąc, w którym firma istnieje, bo inaczej
    odnotowanie w starym programie nie miałoby okresu, do którego się odnosi."""
    for wpis in dane.get("dokument", []):
        nazwa = str(wpis.get("nazwa_pliku", "?"))
        brak = [pole for pole in POLA_DOKUMENTU if pole not in wpis]
        if brak:
            braki.append(f"[[dokument]] {nazwa}: brak pól {', '.join(brak)}")
            continue
        if wpis["rodzaj"] not in RODZAJE_DOKUMENTU or wpis["zrodlo"] not in ZRODLA_DOKUMENTU:
            braki.append(f"[[dokument]] {nazwa}: rodzaj albo zrodło poza zbiorem starego programu")
        if not nazwa or Path(nazwa).name != nazwa or not isinstance(wpis["tresc"], str) or not wpis["tresc"]:
            braki.append(f"[[dokument]] {nazwa!r}: nazwa pliku bez katalogu i niepusta treść")
        if not isinstance(wpis["data_dokumentu"], date) or not _KWOTA.fullmatch(str(wpis["kwota_brutto"])):
            braki.append(f"[[dokument]] {nazwa}: data_dokumentu to data, kwota_brutto to kwota z groszami")
    for wpis in dane.get("zlozenie", []):
        brak = [pole for pole in POLA_ZLOZENIA if pole not in wpis]
        if brak:
            braki.append(f"[[zlozenie]] {wpis.get('rodzaj', '?')}: brak pól {', '.join(brak)}")
            continue
        okres = str(wpis["okres"])
        if (
            wpis["kanal"] not in KANALY_ZLOZENIA
            or wpis["status"] not in STATUSY_ZLOZENIA
            or wpis["zrodlo"] not in ZRODLA_ZLOZENIA
        ):
            braki.append(f"[[zlozenie]] {wpis['rodzaj']}: kanał, status albo zrodło poza zbiorem starego programu")
        if not _OKRES_MIESIAC.fullmatch(okres):
            braki.append(f"[[zlozenie]] {wpis['rodzaj']}: okres {okres!r} ma postać RRRR-MM")
        else:
            pierwszy = date(int(okres[:4]), int(okres[5:7]), 1)
            if not any(o.od <= pierwszy and (o.do is None or pierwszy <= o.do) for o in okresy):
                braki.append(f"[[zlozenie]] {wpis['rodzaj']}: okres {okres} poza okresami firmy")
        zlozono_ok = isinstance(wpis["zlozono"], date)
        if not zlozono_ok or not _KWOTA.fullmatch(str(wpis["kwota"])):
            braki.append(f"[[zlozenie]] {wpis['rodzaj']}: zlozono to data, kwota to kwota z groszami")


def _dokumenty_i_zlozenia(conn: sqlite3.Connection, kontekst: Kontekst, katalog: Path, dane: dict[str, Any]) -> None:
    """Dokumenty z plikiem i złożenia z `firma.toml`, rejestrowane usługami starego programu. Plik leży w
    `dokumenty/` obok bazy, a stary program liczy skrót z jego bajtów. Bez encji żaden dokument
    nie wchodzi do ksiąg."""
    from eliczydlo.uslugi import dokumenty as uslugi_dokumentow
    from eliczydlo.uslugi import zlozenia as uslugi_zlozen

    for wpis in dane.get("dokument", []):
        plik = katalog / KATALOG_DOKUMENTOW / wpis["nazwa_pliku"]
        plik.parent.mkdir(parents=True, exist_ok=True)
        plik.write_text(wpis["tresc"], encoding="utf-8", newline="\n")
        uslugi_dokumentow.zarejestruj_plik(
            conn,
            plik,
            rodzaj=wpis["rodzaj"],
            kontekst=kontekst,
            zrodlo=wpis["zrodlo"],
            numer_dokumentu=wpis["numer_dokumentu"],
            kontrahent_nip=wpis["kontrahent_nip"],
            data_dokumentu=wpis["data_dokumentu"].isoformat(),
            kwota_brutto=str(wpis["kwota_brutto"]),
        )
    for wpis in dane.get("zlozenie", []):
        uslugi_zlozen.odnotuj(
            conn,
            kontekst=kontekst,
            kanal=wpis["kanal"],
            rodzaj=wpis["rodzaj"],
            okres=wpis["okres"],
            kwota=str(wpis["kwota"]),
            zlozono=wpis["zlozono"].isoformat(),
            status=wpis["status"],
            zrodlo=wpis["zrodlo"],
        )


def _profile(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    dane: dict[str, Any],
    okresy: tuple[Okres, ...],
    kod: str,
    nazwa_urzedu: str,
) -> None:
    """Profil podatkowy JDG: pierwszy okres zakłada `zapisz_profil_podatkowy`, kolejne `zaplanuj_zmiane_profilu`,
    które domyka poprzedni dniem przed swoim początkiem. Odpowiedzi o wyłączenia i metodę idą z pliku firmy."""
    from eliczydlo.uslugi import podatki as uslugi_podatki

    adres = str(_pole(dane, "urzad", "adres"))
    czestotliwosc = str(_pole(dane, "vat", "czestotliwosc_jpk"))
    metoda_surowa = _pole(dane, "vat", "metoda_kasowa")
    metoda_kasowa = metoda_surowa if isinstance(metoda_surowa, bool) else None
    for i, okres in enumerate(okresy):
        argumenty: dict[str, Any] = {
            "kontekst": kontekst,
            "forma_opodatkowania": FORMY_OPODATKOWANIA[okres.cecha_opodatkowania],
            "status_vat": okres.vat,
            "czestotliwosc_jpk": czestotliwosc,
            "kod_urzedu_skarbowego": kod,
            "nazwa_urzedu": nazwa_urzedu,
            "adres_urzedu": adres,
            "wylaczenia_art113": _wylaczenia(dane) if okres.vat == "zwolniony" else None,
            "metoda_kasowa": metoda_kasowa,
        }
        if okres.cecha_opodatkowania == "RYCZALT":
            argumenty["wplaty_ryczaltu"] = str(_pole(dane, "ryczalt", "wplaty_ryczaltu"))
        if i == 0:
            uslugi_podatki.zapisz_profil_podatkowy(
                cfg, conn, obowiazuje_od_tekst=okres.od.isoformat(), **argumenty
            )
        else:
            uslugi_podatki.zaplanuj_zmiane_profilu(
                cfg, conn, obowiazuje_od_tekst=okres.od.isoformat(), **argumenty
            )


def _kartoteka_spolki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    firma: str,
    okresy: tuple[Okres, ...],
    dane: dict[str, Any],
) -> None:
    """Kartoteka statusu VAT spółki z o.o. dla każdego okresu. Poprzednia domyka się sama dniem przed nową."""
    from eliczydlo.uslugi import vat_spolki

    podstawa = PODSTAWA_KARTOTEKI.format(firma=firma)
    for okres in okresy:
        czynny = okres.vat == "czynny"
        metoda = _pole(dane, "vat", "metoda_kasowa")
        vat_spolki.ustal(
            cfg,
            conn,
            kontekst=kontekst,
            obowiazuje_od=okres.od,
            status_vat=okres.vat,
            podstawa=podstawa,
            czestotliwosc_jpk=str(_pole(dane, "vat", "czestotliwosc_jpk")) if czynny else None,
            metoda_kasowa=bool(metoda) if czynny else None,
        )


def _cit(
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    firma: str,
    okresy: tuple[Okres, ...],
    dane: dict[str, Any],
) -> None:
    """Kartoteka podatkowa CIT spółki z o.o. od początku każdego okresu z cechą CIT albo CIT_ESTONSKI."""
    from eliczydlo.uslugi import cit as uslugi_cit

    status = str(_pole(dane, "cit", "status_podatnika"))
    czestotliwosc = str(_pole(dane, "cit", "czestotliwosc_zaliczek"))
    podstawa = PODSTAWA_KARTOTEKI.format(firma=firma)
    for okres in okresy:
        if okres.cecha_opodatkowania not in STATUSY_CIT_CECHY:
            continue
        uslugi_cit.ustal_profil(
            conn,
            kontekst=kontekst,
            obowiazuje_od=okres.od,
            status_podatnika=cast("StatusPodatnika", status),
            czestotliwosc_zaliczek=cast("CzestotliwoscZaliczek", czestotliwosc),
            podstawa=podstawa,
        )


def _wspolnicy(cfg: Konfiguracja, conn: sqlite3.Connection, kontekst: Kontekst, dane: dict[str, Any]) -> None:
    """Wspólnicy w kolejności pliku. Wpis z końcem zamyka się zaraz po dodaniu, żeby suma udziałów
    następnego wpisu liczyła tylko wspólników obowiązujących wtedy (`dodaj_wspolnika`)."""
    from eliczydlo.uslugi import spolka_cywilna

    for wpis in dane.get("wspolnik", []):
        wspolnik = spolka_cywilna.dodaj_wspolnika_z_napisu(
            cfg,
            conn,
            kontekst=kontekst,
            nazwa=str(wpis["nazwa"]),
            udzial=f"{wpis['udzial_licznik']}/{wpis['udzial_mianownik']}",
            forma_opodatkowania=FORMY_OPODATKOWANIA[wpis["opodatkowanie"]],
            obowiazuje_od=wpis["od"].isoformat(),
        )
        if wpis.get("do") is not None:
            spolka_cywilna.zakoncz_wspolnika_z_napisu(
                cfg,
                conn,
                kontekst=kontekst,
                wspolnik_id=wspolnik.id,
                obowiazuje_do=wpis["do"].isoformat(),
            )

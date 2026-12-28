"""Zdarzenia podmiotu: daty, które wpisuje człowiek (wpis do KRS, zbycie
udziałów, zmiana zarządu, umowa spółki, uchwała zatwierdzająca sprawozdanie, wykreślenie z KRS).

Każda data trafia do dziennika zdarzeń (encja `zdarzenie_podmiotu`), wzorem
potwierdzenia zer w JPK_KR_PD. Program niczego z niej nie wnioskuje poza
odmową przy danych, które ustawa wyklucza (kapitał i udział poniżej minimum,
opłaty większe od kapitału). Terminy z tych dat liczy `uslugi.skrzynka`
przez `terminy_podmiotu`, a nie ta usługa.

Potwierdzenie przeglądu PKD 2025 też jest wpisem w dzienniku (encja
`pkd_potwierdzenie`). Zapisuje kod, który był w konfiguracji w chwili
potwierdzenia, więc zmiana kodu wymaga potwierdzenia od nowa.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

ENCJA = "zdarzenie_podmiotu"
ENCJA_PKD = "pkd_potwierdzenie"
#: Wycofanie wpisu daty. Jest kolejnym wpisem w dzienniku, który wskazuje wycofany wpis; odczyt go pomija.
OPERACJA_WYCOFANIA = "podmiot.zdarzenie.wycofanie"

#: Rodzaje dat, które człowiek wpisuje. Opis idzie do pomocy CLI.
RODZAJE: dict[str, str] = {
    "wpis_krs": "wpis spółki do KRS (data wpisu)",
    "zbycie_udzialow": "zbycie udziałów (data umowy zbycia)",
    "zmiana_krs": "zmiana danych w KRS, np. zarządu (data zdarzenia, czyli dzień zmiany; od niej liczy się termin KRS)",
    "umowa_spolki": "umowa spółki (data zawarcia; forma s24 albo notarialna)",
    "uchwala_zatwierdzenia": "uchwała zatwierdzająca sprawozdanie (data uchwały, z podaniem dnia bilansowego)",
    "wykreslenie": "wykreślenie spółki z KRS (data wykreślenia; od tego dnia spółka nie ma okresów)",
}

#: Formy umowy spółki. Przy notarialnej podatek płaci notariusz, więc spółka
#: nie dostaje pozycji PCC.
FORMY_UMOWY: tuple[str, ...] = ("s24", "notarialna")

#: Minimalny kapitał zakładowy spółki z o.o. i najniższa wartość udziału
#: (ustawa o spółkach handlowych), w groszach.
KAPITAL_MINIMUM_GROSZE = 500_000
UDZIAL_MINIMUM_GROSZE = 5_000


@dataclass(frozen=True)
class Zdarzenie:
    rodzaj: str
    data: date
    forma: str | None
    kapital_grosze: int | None
    udzial_grosze: int | None
    oplaty_grosze: int | None
    bilans: date | None


@dataclass(frozen=True)
class PotwierdzeniePkd:
    pkd: str


def kwota_grosze(tekst: str, pole: str) -> int:
    """Kwota wpisana przez człowieka („5000”, „5000,50”) w groszach. Napis,
    którego nie da się odczytać, to odmowa, nie zero."""
    try:
        return int((Decimal(tekst.strip().replace(",", ".")) * 100).to_integral_value())
    except InvalidOperation as blad:
        raise NieprawidloweDaneError(
            f"Pole {pole} nie jest kwotą: {tekst!r}.\nCO ZROBIĆ: podaj kwotę w złotych, np. 5000 albo 5000,50.",
            kod="podmiot.zle_dane",
        ) from blad


def _tekst_lub_brak(tekst: str | None) -> str | None:
    """Pole formularza bez wpisu to brak danej, nie zero ani pusty napis."""
    if tekst is None or not tekst.strip():
        return None
    return tekst.strip()


def _data_bilansu(tekst: str | None) -> date | None:
    napis = _tekst_lub_brak(tekst)
    if napis is None:
        return None
    try:
        return date.fromisoformat(napis)
    except ValueError as blad:
        raise NieprawidloweDaneError(
            "Dzień bilansowy musi mieć postać RRRR-MM-DD.", kod="podmiot.zle_dane"
        ) from blad


def _wymagaj_rodzaju(rodzaj: str) -> None:
    if rodzaj not in RODZAJE:
        raise NieprawidloweDaneError(
            f"Nieznany rodzaj zdarzenia „{rodzaj}”. Dozwolone: {', '.join(RODZAJE)}.",
            kod="podmiot.zdarzenie_nieznane",
        )


def _wymagaj_umowy(
    forma: str | None, kapital_grosze: int | None, udzial_grosze: int | None, oplaty_grosze: int | None
) -> None:
    if forma not in FORMY_UMOWY:
        raise NieprawidloweDaneError(
            f"Umowa spółki wymaga formy: {', '.join(FORMY_UMOWY)}.", kod="podmiot.umowa_forma"
        )
    if kapital_grosze is None or udzial_grosze is None:
        raise NieprawidloweDaneError(
            "Umowa spółki wymaga kapitału zakładowego i wartości udziału. Brak danej to odmowa, "
            "program nie zakłada wartości.",
            kod="podmiot.umowa_brak_danych",
        )
    if kapital_grosze < KAPITAL_MINIMUM_GROSZE:
        raise NieprawidloweDaneError(
            "Kapitał zakładowy poniżej 5 000 zł nie pozwala założyć spółki z o.o.",
            kod="podmiot.kapital_ponizej_minimum",
        )
    if udzial_grosze < UDZIAL_MINIMUM_GROSZE:
        raise NieprawidloweDaneError(
            "Wartość udziału poniżej 50 zł nie pozwala założyć spółki z o.o.",
            kod="podmiot.udzial_ponizej_minimum",
        )
    if forma == "s24":
        if oplaty_grosze is None:
            raise NieprawidloweDaneError(
                "Umowa S24 wymaga opłat sądowych i notarialnych (także 0 zł). Brak danej to odmowa.",
                kod="podmiot.umowa_brak_oplat",
            )
        if oplaty_grosze < 0:
            raise NieprawidloweDaneError(
                "Opłaty nie mogą być ujemne: podstawa PCC byłaby zawyżona.",
                kod="podmiot.umowa_ujemne_oplaty",
            )
        if oplaty_grosze > kapital_grosze:
            raise NieprawidloweDaneError(
                "Opłaty większe niż kapitał: podstawa PCC byłaby ujemna.",
                kod="podmiot.oplaty_wieksze_niz_kapital",
            )


def zapisz_zdarzenie(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    data: date,
    kontekst: Kontekst,
    forma: str | None = None,
    kapital: str | None = None,
    udzial: str | None = None,
    oplaty: str | None = None,
    bilans_tekst: str | None = None,
) -> Zdarzenie:
    """Zapisuje datę zdarzenia podmiotu w dzienniku. Kwoty i dzień bilansowy
    przychodzą jako napisy, tak jak wpisuje je człowiek; pusty napis to brak
    danej. Odmowa przed zapisem, gdy dane są niepełne albo wykluczone przez ustawę."""
    _wymagaj_rodzaju(rodzaj)
    forma = _tekst_lub_brak(forma)
    kapital_tekst = _tekst_lub_brak(kapital)
    udzial_tekst = _tekst_lub_brak(udzial)
    oplaty_tekst = _tekst_lub_brak(oplaty)
    kapital_grosze = None if kapital_tekst is None else kwota_grosze(kapital_tekst, "kapitał")
    udzial_grosze = None if udzial_tekst is None else kwota_grosze(udzial_tekst, "udział")
    oplaty_grosze = None if oplaty_tekst is None else kwota_grosze(oplaty_tekst, "opłaty")
    bilans = _data_bilansu(bilans_tekst)
    if rodzaj == "umowa_spolki":
        _wymagaj_umowy(forma, kapital_grosze, udzial_grosze, oplaty_grosze)
    if rodzaj == "uchwala_zatwierdzenia" and bilans is None:
        raise NieprawidloweDaneError(
            "Uchwała zatwierdzająca wymaga dnia bilansowego, którego dotyczy.",
            kod="podmiot.uchwala_brak_bilansu",
        )
    zdarzenie = Zdarzenie(
        rodzaj=rodzaj,
        data=data,
        forma=forma,
        kapital_grosze=kapital_grosze,
        udzial_grosze=udzial_grosze,
        oplaty_grosze=oplaty_grosze,
        bilans=bilans,
    )
    # Ten sam wpis drugi raz podwoiłby terminy liczone z dziennika, a z okna i strony nie da się
    # go zabrać bez wycofania. Porównanie pól, a nie samego rodzaju i daty: inna kwota to inny wpis.
    if zdarzenie in odczytaj(conn):
        raise NieprawidloweDaneError(
            f"Takie zdarzenie już jest zapisane: {RODZAJE[rodzaj]} z {data.isoformat()}, a pozostałe pola są te same. "
            "Drugi wpis podwoiłby terminy. Jeśli zapisany wpis jest błędny, wycofaj go (`zdarzenia wycofaj`).",
            kod="podmiot.zdarzenie_istnieje",
        )
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            f"podmiot.zdarzenie.{rodzaj}",
            ENCJA,
            dane_po=_na_slownik(zdarzenie),
        )
    return zdarzenie


def _na_slownik(zdarzenie: Zdarzenie) -> dict[str, object]:
    return {
        "rodzaj": zdarzenie.rodzaj,
        "data": zdarzenie.data.isoformat(),
        "forma": zdarzenie.forma,
        "kapital_grosze": zdarzenie.kapital_grosze,
        "udzial_grosze": zdarzenie.udzial_grosze,
        "oplaty_grosze": zdarzenie.oplaty_grosze,
        "bilans": zdarzenie.bilans.isoformat() if zdarzenie.bilans else None,
    }


def _wycofane(wpisy: list[sqlite3.Row]) -> set[int]:
    """Id wpisów dziennika, które któreś wycofanie wskazuje."""
    return {
        json.loads(str(wpis["dane_po"]))["wycofuje"]
        for wpis in wpisy
        if wpis["operacja"] == OPERACJA_WYCOFANIA
    }


def odczytaj_z_id(
    conn: sqlite3.Connection, rodzaj: str | None = None
) -> tuple[tuple[int, Zdarzenie], ...]:
    """Zapisane daty zdarzeń od najstarszej, z id wpisu dziennika (do wycofania), opcjonalnie jednego
    rodzaju. Wycofane wpisy i same wycofania nie wchodzą do wyniku."""
    wpisy = dziennik.wpisy(conn, ENCJA)
    wycofane = _wycofane(wpisy)
    wynik: list[tuple[int, Zdarzenie]] = []
    for wpis in wpisy:
        if wpis["operacja"] == OPERACJA_WYCOFANIA or wpis["id"] in wycofane:
            continue
        dane = json.loads(str(wpis["dane_po"]))
        if rodzaj is not None and dane["rodzaj"] != rodzaj:
            continue
        wynik.append(
            (
                wpis["id"],
                Zdarzenie(
                    rodzaj=dane["rodzaj"],
                    data=date.fromisoformat(dane["data"]),
                    forma=dane["forma"],
                    kapital_grosze=dane["kapital_grosze"],
                    udzial_grosze=dane["udzial_grosze"],
                    oplaty_grosze=dane["oplaty_grosze"],
                    bilans=date.fromisoformat(dane["bilans"]) if dane["bilans"] else None,
                ),
            )
        )
    return tuple(wynik)


def odczytaj(conn: sqlite3.Connection, rodzaj: str | None = None) -> tuple[Zdarzenie, ...]:
    """Wszystkie zapisane daty zdarzeń od najstarszej, opcjonalnie jednego rodzaju, bez wycofanych."""
    return tuple(zdarzenie for _, zdarzenie in odczytaj_z_id(conn, rodzaj))


def wycofaj(conn: sqlite3.Connection, *, wpis_id: int, kontekst: Kontekst) -> None:
    """Wycofuje zapisaną datę zdarzenia podmiotu. Pomyłka (np. rok 2028 zamiast 2027) przestaje liczyć
    terminy, a wpis zostaje w dzienniku jako ślad. Wycofać można tylko zdarzenie, które nie jest już
    wycofane; `wpis_id` to id wpisu z `odczytaj_z_id`."""
    wpisy = dziennik.wpisy(conn, ENCJA)
    wiersz = next((w for w in wpisy if w["id"] == wpis_id and w["operacja"] != OPERACJA_WYCOFANIA), None)
    if wiersz is None:
        raise NieprawidloweDaneError(
            f"Nie ma zapisanej daty zdarzenia nr {wpis_id}. Numery pokazuje `zdarzenia lista`.",
            kod="podmiot.zdarzenie_nie_ma",
        )
    if wpis_id in _wycofane(wpisy):
        raise NieprawidloweDaneError(
            f"Zdarzenie nr {wpis_id} jest już wycofane.", kod="podmiot.zdarzenie_wycofane"
        )
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            OPERACJA_WYCOFANIA,
            ENCJA,
            dane_przed=json.loads(str(wiersz["dane_po"])),
            dane_po={"wycofuje": wpis_id},
            encja_id=wpis_id,
        )


def kod_pkd(cfg: Konfiguracja) -> str:
    """Kod PKD z `config.toml` [firma], bez odczytu pliku i bez skrótu. Skrzynka i potwierdzenie PKD
    czytają kod z konfiguracji w pamięci, więc działają również bez pliku na dysku."""
    return str(cfg.dane_surowe.get("firma", {}).get("pkd", "")).strip()


def potwierdz_pkd(cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst) -> PotwierdzeniePkd:
    """Zapisuje potwierdzenie, że firma ma kod PKD 2025 z konfiguracji.
    Bez kodu w konfiguracji nie ma czego potwierdzać: odmowa."""
    pkd = kod_pkd(cfg)
    if not pkd:
        raise NieprawidloweDaneError(
            "W config.toml [firma] pkd jest puste. Wpisz kod PKD 2025 firmy, zanim go potwierdzisz.",
            kod="podmiot.pkd_brak",
        )
    with operacja(conn, kontekst), transakcja(conn):
        dziennik.zapisz(
            conn,
            "podmiot.pkd.potwierdz",
            ENCJA_PKD,
            dane_po={"pkd": pkd},
        )
    return PotwierdzeniePkd(pkd=pkd)


def pkd_potwierdzony(cfg: Konfiguracja, conn: sqlite3.Connection) -> bool:
    """Czy kod PKD z konfiguracji został potwierdzony w dzienniku. Pusty kod
    nie jest potwierdzony."""
    pkd = kod_pkd(cfg)
    if not pkd:
        return False
    return any(
        json.loads(str(wpis["dane_po"]))["pkd"] == pkd
        for wpis in dziennik.wpisy(conn, ENCJA_PKD)
    )


@dataclass(frozen=True)
class PoczatekSpolki:
    """Najwcześniejszy ślad istnienia spółki. `z_configu` znaczy, że o dacie decyduje
    `data_rozpoczecia` z `[dzialalnosc]` configu, a nie wpis KRS. Przy równej dacie wygrywa KRS.
    `krs` to najwcześniejszy wpis KRS, niezależnie od tego, które źródło wygrało (`None`, gdy go nie ma)."""

    data: date
    z_configu: bool
    krs: date | None


def poczatek_spolki_zrodlo(cfg: Konfiguracja, conn: sqlite3.Connection) -> PoczatekSpolki | None:
    """Najwcześniejszy dzień, od którego spółka istnieje: wpis do KRS ze zdarzeń podmiotu albo
    data rozpoczęcia z `[dzialalnosc]` configu, z podaniem, które z nich wygrało. `None`, gdy nie
    ma żadnej z nich.

    Najwcześniejszy ślad, bo o tym, czy był rok poprzedni, decyduje samo istnienie spółki: spółka
    wpisana do KRS wcześniej niż zaczęła działać już wtedy istniała."""
    dane = cfg.dane_surowe.get("dzialalnosc", {}).get("data_rozpoczecia")
    krs = min((zdarzenie.data for zdarzenie in odczytaj(conn, "wpis_krs")), default=None)
    if isinstance(dane, date) and (krs is None or dane < krs):
        return PoczatekSpolki(data=dane, z_configu=True, krs=krs)
    if krs is None:
        return None
    return PoczatekSpolki(data=krs, z_configu=False, krs=krs)


def poczatek_spolki(cfg: Konfiguracja, conn: sqlite3.Connection) -> date | None:
    """Sama data z `poczatek_spolki_zrodlo`, bez źródła."""
    zrodlo = poczatek_spolki_zrodlo(cfg, conn)
    return None if zrodlo is None else zrodlo.data

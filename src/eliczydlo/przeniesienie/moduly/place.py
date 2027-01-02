"""Przeniesienie umów płacowych: umowa, rezygnacja z PPK, zwolnienia z art. 21 i zakres składek.

Stara `umowa_placowa` ma jeden wiersz na umowę, więc każdy wiersz staje się osobną umową i zachowuje numer:
`id` i `umowa_nr` są równe. Zależne tabele wskazują ten numer, bo wskazują pierwsze okno umowy.

Kwota należności przechodzi w groszach bez zaokrąglania. Różnicy kwoty nie przyjmuje się nigdy: dowód zestawia
obie strony, zgłasza je jako różnicę i przełączenie się nie udaje.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from datetime import date

from eliczydlo.przeniesienie import wartosci as odczyt
from eliczydlo.przeniesienie.cel import Cel, Pochodzenie
from eliczydlo.przeniesienie.ladowanie import Faza, Ladowanie
from eliczydlo.przeniesienie.wartosci import KOD_ZLA_WARTOSC, ZlaWartosc, wiersz_starej
from eliczydlo.przeniesienie.zrodlo import Zrodlo
from eliczydlo.silnik.baza.klasy import SqlWartosc

TABELA_UMOWY = "umowa_placowa"
TABELA_PPK = "ppk_zdarzenie"
TABELA_ZWOLNIEN = "umowa_zwolnienie_art21"
TABELA_ZAKRESU_STARA = "zakres_skladek_umowy"
TABELA_ZAKRESU = "zakres_skladek"

# Stare tabele z DEFAULT strftime zapisują czas w UTC z milisekundami i końcówką `Z`, tak jak bank.py i rdzen.py.
_CZAS_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z")

# Stary `rodzaj` zwolnienia na punkt nowej tabeli. Emeryt z art. 21 ust. 1 pkt 154 to senior w nowym układzie.
PUNKTY_ZWOLNIEN: Mapping[str, str] = {
    "powrot_152": "powrot_152",
    "rodzina_153": "rodzina_153",
    "emeryt_154": "senior_154",
}
# Ulga po powrocie trwa cztery kolejne lata, a stary program zapisywał tylko pierwszy rok.
LATA_ULGI_PO_POWROCIE = 3
# Zwolnienie rodziny wymaga czworga dzieci. Mniej może być błędem wpisu, więc program pyta, nie odmawia.
MIN_DZIECI_RODZINA = 4
# Stary program nie zapisywał uczestnictwa w PPK, więc jedyna dozwolona wartość pola to brak uczestnictwa.
PPK_BEZ_UCZESTNICTWA = "nie_uczestniczy"
# Wzorzec ułamka etatu zapisanego w starej bazie jako licznik/mianownik.
_WYMIAR = re.compile(r"([1-9][0-9]*)/([1-9][0-9]*)")

KOD_ROK_ZAKONCZENIA = "place.zwolnienie_rok_zakonczenia"
OPIS_ROK_ZAKONCZENIA = "Sprawdź w oświadczeniu ostatni rok zwolnienia po powrocie do Polski."
KOD_DZIECI_RODZINA = "place.zwolnienie_dzieci"
WYBORY_SPRAWDZONO = ("sprawdzono",)
CO_DALEJ_ZAPIS = "Popraw ten wiersz w starym programie i ponów przeniesienie. Stary plik zostaje bez zmian."


def umowy(z: Zrodlo, c: Cel) -> None:
    """Przenosi umowy z ich rezygnacją z PPK, potem zwolnienia i zakres składek, bo te wskazują umowy."""
    for w in z.wiersze(TABELA_UMOWY):
        _umowa(c, w)
    widziane: set[str] = set()
    for w in z.wiersze(TABELA_ZWOLNIEN):
        _zwolnienie(c, w, widziane)
    for w in z.wiersze(TABELA_ZAKRESU_STARA):
        _zakres(c, w)


def _umowa(c: Cel, w: Mapping[str, object]) -> None:
    zrodla = (Pochodzenie(TABELA_UMOWY, _stare_id(w["id"])),)
    with wiersz_starej(c, TABELA_UMOWY, w["id"]):
        nr = odczyt.calkowita("id", w["id"])
        wiersz, rezygnacja = _czytaj_umowe(nr, w)
        if _zapisz(c, TABELA_UMOWY, zrodla, wiersz, nr=nr) is None:
            return
        if rezygnacja is not None:
            # Rezygnacja to zdarzenie, więc nie zmienia wiersza umowy; wskazuje ją ten sam wiersz starej bazy.
            _zapisz(
                c,
                TABELA_PPK,
                zrodla,
                {"umowa_placowa_id": nr, "rodzaj": "rezygnacja", "dzien": rezygnacja.isoformat()},
            )


def _czytaj_umowe(nr: int, w: Mapping[str, object]) -> tuple[dict[str, SqlWartosc], date | None]:
    """Kolumny nowej umowy i dzień rezygnacji z PPK. Zła wartość rzuca `ZlaWartosc`, a wiersz nie trafia do bazy."""
    licznik, mianownik = _wymiar(w["wymiar_etatu"])
    pit2 = odczyt.calkowita("pit2", w["pit2"])
    wiersz: dict[str, SqlWartosc] = {
        "umowa_nr": nr,
        "osoba_id": odczyt.calkowita("ubezpieczony_id", w["ubezpieczony_id"]),
        "rodzaj": odczyt.tekst(w["rodzaj"]),
        "od": odczyt.data("obowiazuje_od", w["obowiazuje_od"]).isoformat(),
        "do": _iso(_data_lub_brak("obowiazuje_do", w["obowiazuje_do"])),
        "wynagradzany": odczyt.calkowita("wynagradzany", w["wynagradzany"]),
        "kup": odczyt.tekst(w["kup"]),
        "pit2": pit2,
        # Liczba płatników istnieje tylko przy PIT-2, a przy braku PIT-2 nowa tabela wymaga pustego pola.
        "pit2_platnikow": odczyt.calkowita_lub_brak("pit2_platnikow", w["pit2_platnikow"]) if pit2 == 1 else None,
        "wniosek_31c": odczyt.calkowita("wniosek_31c", w["wniosek_31c"]),
        "oswiadczenie_innego_tytulu": odczyt.tekst(w["oswiadczenie_innego_tytulu"]),
        "oswiadczenie_data": _iso(_data_lub_brak("oswiadczenie_data", w["oswiadczenie_data"])),
        "zarzad_inny_platnik": odczyt.calkowita_lub_brak("zarzad_inny_platnik", w["zarzad_inny_platnik"]),
        "wymiar_licznik": licznik,
        "wymiar_mianownik": mianownik,
        "dzielo_na_rzecz_pracodawcy": odczyt.calkowita_lub_brak(
            "dzielo_na_rzecz_pracodawcy", w["dzielo_na_rzecz_pracodawcy"]
        ),
        "zwolnienie_fp": odczyt.tekst(w["zwolnienie_fp"]),
        "zwolnienie_fp_data": _iso(_data_lub_brak("zwolnienie_fp_data", w["zwolnienie_fp_data"])),
        "naleznosc_umowy_gr": odczyt.kwota_gr_lub_brak("naleznosc_umowy", w["naleznosc_umowy"]),
        "naleznosc_nieokreslona": odczyt.calkowita("naleznosc_nieokreslona", w["naleznosc_nieokreslona"]),
        "utworzono": _utworzono(w["utworzono_ts"]),
    }
    return wiersz, _ppk_rezygnacja(w["ppk"], w["ppk_rezygnacja"])


def _ppk_rezygnacja(ppk: object, rezygnacja: object) -> date | None:
    """Dzień rezygnacji z PPK. Brak daty to brak zdarzenia, a nieznane uczestnictwo to zła wartość."""
    if odczyt.tekst(ppk) not in (None, PPK_BEZ_UCZESTNICTWA):
        raise ZlaWartosc("ppk", ppk, f"pusto albo {PPK_BEZ_UCZESTNICTWA}")
    return _data_lub_brak("ppk_rezygnacja", rezygnacja)


def _zwolnienie(c: Cel, w: Mapping[str, object], widziane: set[str]) -> None:
    # Stara tabela zwolnień nie ma numeru wiersza, więc klucz to umowa, rodzaj i data oświadczenia.
    zrodla = (
        Pochodzenie(
            TABELA_ZWOLNIEN,
            _stare_id(w["umowa_placowa_id"], w["rodzaj"], w["data_oswiadczenia"]),
        ),
    )
    # Stara tabela nie ma klucza, więc dwa takie same wpisy mogą się trafić.
    # Drugi odmawiam z opisem, nie wpisuję go po cichu.
    if zrodla[0].stare_id in widziane:
        c.odmowa(
            KOD_ZLA_WARTOSC,
            zrodla,
            "Zwolnienie z tą samą umową, rodzajem i datą oświadczenia jest w starej bazie wpisane dwa razy. "
            "Drugi wpis nie trafia do nowej bazy.",
            CO_DALEJ_ZAPIS,
        )
        return
    widziane.add(zrodla[0].stare_id)
    with wiersz_starej(c, TABELA_ZWOLNIEN, zrodla[0].stare_id):
        stara_umowa = odczyt.calkowita("umowa_placowa_id", w["umowa_placowa_id"])
        punkt = _punkt_zwolnienia(w["rodzaj"])
        dzien = odczyt.data("data_oswiadczenia", w["data_oswiadczenia"])
        rok_od = odczyt.calkowita_lub_brak("rok_od", w["rok_od"])
        # Rok końca ulgi liczy się tylko po powrocie. Dla innych punktów rok_od zostaje bez rok_do, co odrzuca CHECK.
        rok_do = rok_od + LATA_ULGI_PO_POWROCIE if punkt == "powrot_152" and rok_od is not None else None
        dzieci = _dzieci(punkt, w["dzieci"])
        nowa_umowa = c.nowe_id(Pochodzenie(TABELA_UMOWY, str(stara_umowa)), TABELA_UMOWY)
        if nowa_umowa is None:
            # Bez umowy w nowej bazie zwolnienia nie ma do czego wskazać, a odmowa umowy jest już w raporcie.
            return
        wiersz: dict[str, SqlWartosc] = {
            "umowa_placowa_id": nowa_umowa,
            "punkt": punkt,
            "stosuj": 1,
            "rok_od": rok_od,
            "rok_do": rok_do,
            "od": dzien.isoformat(),
            "do": None,
            "data_oswiadczenia": dzien.isoformat(),
        }
        if _zapisz(c, TABELA_ZWOLNIEN, zrodla, wiersz) is None:
            return
        if punkt == "powrot_152":
            c.sprawa(KOD_ROK_ZAKONCZENIA, zrodla, OPIS_ROK_ZAKONCZENIA, WYBORY_SPRAWDZONO)
        if dzieci is not None and dzieci < MIN_DZIECI_RODZINA:
            c.sprawa(KOD_DZIECI_RODZINA, zrodla, _opis_dzieci(dzieci), WYBORY_SPRAWDZONO)


def _zakres(c: Cel, w: Mapping[str, object]) -> None:
    # Zakres składek nie ma numeru wiersza, więc klucz to umowa i rodzaj składki.
    zrodla = (Pochodzenie(TABELA_ZAKRESU_STARA, _stare_id(w["umowa_placowa_id"], w["skladka"])),)
    with wiersz_starej(c, TABELA_ZAKRESU_STARA, zrodla[0].stare_id):
        stara_umowa = odczyt.calkowita("umowa_placowa_id", w["umowa_placowa_id"])
        nowa_umowa = c.nowe_id(Pochodzenie(TABELA_UMOWY, str(stara_umowa)), TABELA_UMOWY)
        if nowa_umowa is None:
            return
        _zapisz(
            c,
            TABELA_ZAKRESU,
            zrodla,
            {"umowa_placowa_id": nowa_umowa, "skladka": odczyt.tekst(w["skladka"])},
        )


def _zapisz(
    c: Cel,
    tabela: str,
    zrodla: tuple[Pochodzenie, ...],
    wiersz: Mapping[str, SqlWartosc],
    *,
    nr: int | None = None,
) -> int | None:
    """Wstawia wiersz. Gdy nowa baza go nie przyjmie (CHECK, UNIQUE albo wyzwalacz), to odmowa, a nie wyjątek."""
    try:
        return c.wstaw(tabela, wiersz, zrodla=zrodla, id=nr)
    except sqlite3.IntegrityError as blad:
        c.odmowa(
            KOD_ZLA_WARTOSC,
            zrodla,
            f"Wiersz nie przechodzi kontroli nowej bazy w tabeli {tabela}: {blad}.",
            CO_DALEJ_ZAPIS,
        )
        return None


def _stare_id(*klucz: object) -> str:
    """Tekst klucza tak, jak trafia do `przeniesienie_id`: jedna wartość jako tekst, wiele jako lista JSON."""
    teksty = [_tekst(v) for v in klucz]
    if len(teksty) == 1:
        return teksty[0]
    return json.dumps(teksty, ensure_ascii=False)


def _tekst(wartosc: object) -> str:
    # Ten sam zapis co w dowodzie, żeby klucz zapisany przy ładowaniu znalazł się przy porównaniu.
    if wartosc is None:
        return "NULL"
    if isinstance(wartosc, bytes):
        return wartosc.hex()
    return str(wartosc)


def _utworzono(wartosc: object) -> str:
    """Czas zapisu już jest w UTC z milisekundami, więc przechodzi bez zmian. Inny kształt to zła wartość."""
    napis = odczyt.tekst(wartosc)
    if napis is None or not _CZAS_UTC.fullmatch(napis):
        raise ZlaWartosc("utworzono_ts", wartosc, "czas UTC RRRR-MM-DDTGG:MM:SS.SSSZ")
    return napis


def _wymiar(wartosc: object) -> tuple[int | None, int | None]:
    """Licznik i mianownik z zapisu `a/b`. Brak wymiaru to para pustych pól, a inny zapis to zła wartość."""
    napis = odczyt.tekst(wartosc)
    if napis is None:
        return None, None
    dopasowanie = _WYMIAR.fullmatch(napis)
    if dopasowanie is None:
        raise ZlaWartosc("wymiar_etatu", wartosc, "ułamek etatu w postaci licznik/mianownik")
    return int(dopasowanie.group(1)), int(dopasowanie.group(2))


def _punkt_zwolnienia(wartosc: object) -> str:
    rodzaj = odczyt.tekst(wartosc)
    if rodzaj is None or rodzaj not in PUNKTY_ZWOLNIEN:
        raise ZlaWartosc("rodzaj", wartosc, "powrot_152, rodzina_153 albo emeryt_154")
    return PUNKTY_ZWOLNIEN[rodzaj]


def _dzieci(punkt: str, wartosc: object) -> int | None:
    """Liczba dzieci tylko przy rodzinie. Bez niej nie wiadomo, czy zwolnienie przysługuje, więc to zła wartość."""
    if punkt != "rodzina_153":
        return None
    dzieci = odczyt.calkowita_lub_brak("dzieci", wartosc)
    if dzieci is None:
        raise ZlaWartosc("dzieci", wartosc, "liczba dzieci")
    return dzieci


def _opis_dzieci(dzieci: int) -> str:
    return (
        f"W starym programie wpisano {dzieci} dzieci, a zwolnienie wymaga co najmniej czworga. "
        "Sprawdź oświadczenie."
    )


def _data_lub_brak(pole: str, wartosc: object) -> date | None:
    return None if wartosc is None else odczyt.data(pole, wartosc)


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()


LADOWANIE: tuple[Ladowanie, ...] = (Ladowanie(faza=Faza.KARTOTEKI, funkcja=umowy),)

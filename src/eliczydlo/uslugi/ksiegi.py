"""Warstwa usług ksiąg handlowych — jedyna brama do mutacji ksiąg.

Symetryczna do `uslugi.kpir`: CLI i (przyszłe) GUI wołają WYŁĄCZNIE
funkcje tego modułu, nigdy `ksiegi.*` wprost. Powód jest ten sam, co
przy KPiR i pilnuje go reguła 1 testu architektury: tutaj operacja
dostaje kopertę kontekstu (`command_id`, `source`, `reason`) i
sprawdzenie, że baza należy do podmiotu z koperty. Mutacja wywołana z
pominięciem tej warstwy omija jedno i drugie — i robi to po cichu, bo
działa.

Rozgałęzienie po formie prawnej podmiotu ma zamieszkać TUTAJ i w
nawigacji, nigdy jako `if spółka` w module domenowym.
Sama forma prawna jest przedmiotem osobnej zmiany; ten moduł jest
miejscem, w którym się o nią zapyta, gdy powstanie.

Wyjątki domenowe (`ksiegi.dekret_niezbilansowany`,
`ksiegi.okres_zamkniety`, `ksiegi.konto_nieznane`, …) propagują się
BEZ zmiany typu — wołający
decyduje, jak je pokazać.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from eliczydlo import __version__ as wersja_programu
from eliczydlo.bledy import KsiegiError, NieprawidloweDaneError
from eliczydlo.core import dziennik as core_dziennik
from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.core.plik_wyniku import zapisz_wpis_z_plikiem
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksef import widok as ksef_widok
from eliczydlo.ksiegi import amortyzacja as ksiegi_amortyzacja
from eliczydlo.ksiegi import bilans_otwarcia as ksiegi_bilans_otwarcia
from eliczydlo.ksiegi import dekretacja as ksiegi_dekretacja
from eliczydlo.ksiegi import dokumentacja_polityki as ksiegi_dokumentacja
from eliczydlo.ksiegi import dziennik as ksiegi_dziennik
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.ksiegi import ksiega_glowna as ksiegi_ksiega_glowna
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.ksiegi import osoba as ksiegi_osoba
from eliczydlo.ksiegi import obroty_salda as ksiegi_obroty_salda
from eliczydlo.ksiegi import plan_kont as ksiegi_plan_kont
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi import reguly_konta as ksiegi_reguly_konta
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi import wycena_zobowiazan as ksiegi_wycena
from eliczydlo.ksiegi import sprawozdanie as ksiegi_sprawozdanie
from eliczydlo.ksiegi import sprawozdanie_xml as ksiegi_sprawozdanie_xml
from eliczydlo.ksiegi import zamkniecie as ksiegi_zamkniecie
from eliczydlo.zlozenia import model as zlozenia_model
from eliczydlo.ksiegi.amortyzacja import RataAmortyzacji, WynikOdpisu
from eliczydlo.ksiegi.bilans_otwarcia import PozycjaBilansuOtwarcia
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi.ksiega_glowna import KsiegaKonta
from eliczydlo.ksiegi.model import (
    PODSTAWA_NKUP_LIMIT_ODPISU,
    TEKST_POTWIERDZENIA_INNEGO_KOSZTU,
    OkresObrotowy,
    RecznyNkup,
    RodzajKonta,
    TypDowodu,
    TypSalda,
)
from eliczydlo.ksiegi.obroty_salda import ZestawienieObrotowISald
from eliczydlo.ksiegi.plan_kont import Konto
from eliczydlo.ksiegi.polityka import (
    AmortyzacjaBilansowa,
    Leasing,
    OdroczonyPodatek,
    PolitykaRachunkowosci,
    RachunekPrzeplywow,
    WariantRzis,
    ZalacznikSprawozdania,
)
from eliczydlo.ksiegi.sprawozdanie import DaneProgow, Sprawozdanie, WierszSprawozdania
from eliczydlo.ksiegi.zamkniecie import WynikZamknieciaOkresu
from eliczydlo.kpir import kst as kpir_kst
from eliczydlo.kpir.reguly import znormalizuj_nip
from eliczydlo.kpir import srodki_trwale as kpir_srodki_trwale
from eliczydlo.kursy.nbp import WynikKursu, przelicz_na_zlote
from eliczydlo.place import kartoteka as place_kartoteka
from eliczydlo.podatki import cit as podatki_cit
from eliczydlo.podatki import rejestr_regul
from eliczydlo.podatki import wplaty as podatki_wplaty
from eliczydlo.ksiegi.rozrachunki import (
    PozycjaWyciaguDoRozliczenia,
    RodzajRozrachunku,
    Rozliczenie,
    Rozrachunek,
    Wiekowanie,
    ZgodnoscZKsiega,
    zapis_z_dekretu_storna,
)
from eliczydlo.rejestr_vat.model import PodstawaCzesciowego, PrawoDoOdliczenia
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi import plan_zmiany
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.eksport import eksportuj_po_zmianie
from eliczydlo.uslugi.wejscie import operacja

_MIESIAC = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")

__all__ = [
    "AmortyzacjaBilansowa",
    "Konto",
    "KsiegaKonta",
    "Leasing",
    "OdroczonyPodatek",
    "OcenaJednostki",
    "OkresObrotowy",
    "PolitykaRachunkowosci",
    "PozycjaBilansuOtwarcia",
    "PozycjaDekretu",
    "PozycjaWyciaguDoRozliczenia",
    "RachunekPrzeplywow",
    "RataAmortyzacji",
    "RodzajRozrachunku",
    "Rozliczenie",
    "Rozrachunek",
    "Sprawozdanie",
    "WariantRzis",
    "Wiekowanie",
    "WierszSprawozdania",
    "WynikOdpisu",
    "WynikZamknieciaOkresu",
    "ZalacznikSprawozdania",
    "ZestawienieObrotowISald",
    "ZgodnoscZKsiega",
    "cofnij_rozliczenie",
    "dodaj_konto",
    "dodaj_regule_konta",
    "dekrety_okresu",
    "daty_dekretow",
    "pobierz_reguly_konta",
    "usun_regule_konta",
    "eksportuj_ksiege_glowna",
    "eksportuj_sprawozdanie",
    "eksportuj_zestawienie",
    "historia_polityki",
    "konta",
    "konto_rozrachunkowe_kontrahenta",
    "ksiega_glowna",
    "obroty_i_salda",
    "okresy",
    "otworz_okres_obrotowy",
    "otworz_rozrachunek",
    "pieczec_okresu",
    "plan_amortyzacji",
    "polityka_rachunkowosci",
    "pozycje_wyciagu_bez_rozliczenia",
    "rozlicz_rozrachunek",
    "rozlicz_wynik_finansowy",
    "rozliczenia_rozrachunku",
    "rozrachunek",
    "rozrachunki",
    "zapisy_do_rozliczenia",
    "saldo_konta",
    "sprawozdanie",
    "stornuj_dekret",
    "zdanie_o_wplacie_po_stornie",
    "stornuj_dekret_i_eksportuj",
    "uzupelnij_dowod_dekretu",
    "uzupelnij_dowod_dekretu_i_eksportuj",
    "zaksieguj_dekret_i_eksportuj",
    "progi_jednostki",
    "ustaw_status_roku_poprzedniego",
    "ustal_polityke_rachunkowosci",
    "CzlonekZarzadu",
    "czlonek_zarzadu_z_wpisu",
    "zapisz_podpis_i_badanie",
    "zapisz_zatrudnienie",
    "ustal_stawke_amortyzacji_bilansowej",
    "ustaw_dane_samochodu",
    "plan_naprawy_limitu_samochodu",
    "PlanNaprawyLimitu",
    "WynikNaprawyLimitu",
    "zatwierdz_naprawe_limitu_samochodu",
    "ustaw_konto_sprawozdania",
    "ustaw_znacznik_jpk_kr",
    "wiekowanie",
    "wprowadz_bilans_otwarcia",
    "wprowadz_bilans_otwarcia_i_eksportuj",
    "zaksieguj_dekret",
    "zaksieguj_odpis_amortyzacyjny",
    "zaksieguj_odpis_amortyzacyjny_i_eksportuj",
    "zamknij_konto",
    "zamknij_okres",
    "zasiej_plan_kont",
    "zatwierdz_dekret",
    "zapisz_dekret_roboczy",
    "zgodnosc_rozrachunkow_z_ksiega",
]


#: Najdłuższy okres obrotowy, jaki przyjmuje program: 12 pełnych miesięcy roku plus 11. Ustawa o rachunkowości
#: (art. 3 ust. 1 pkt 9) nie podaje górnej granicy, a dłuższy okres bywa literówką w dacie (np. 2028 zamiast 2026).
_NAJDLUZEJ_OKRES_MIESIECY = 23

#: Okres dłuższy niż 12 miesięcy przechodzi tylko z podstawą wpisaną przez człowieka. Bez zmiany roku obrotowego
#: wolno go też tylko jako pierwszy okres spółki z początkiem w drugiej połowie roku (patrz
#: `_wymagaj_pierwszy_okres_od_polowy_roku`). Pozostałych warunków z art. 3 ust. 1 pkt 9 UoR program nie sprawdza,
#: więc podstawa idzie do dziennika.
_NAJDLUZEJ_OKRES_BEZ_PODSTAWY_MIESIECY = 12


def miesiace_okresu(data_od: date, data_do: date) -> int:
    """Liczba miesięcy kalendarzowych objętych okresem; częściowy miesiąc liczy się jako pełny."""
    return (data_do.year - data_od.year) * 12 + data_do.month - data_od.month + 1


def _wymagaj_bez_luki(conn: sqlite3.Connection, *, nazwa: str, data_od: date, data_do: date) -> None:
    """Nowy okres przylega do okresu przed nim i po nim: dzień bez okresu nie przyjąłby żadnego dekretu.
    Długość i dzień końca okresu sprawdzają `_wymagaj_dlugosc_okresu` i model."""
    okresy = ksiegi_model.okresy(conn)
    poprzedni = [o for o in okresy if o.data_do < data_od]
    if poprzedni:
        ostatni = max(poprzedni, key=lambda o: o.data_do)
        if ostatni.data_do + timedelta(days=1) != data_od:
            raise NieprawidloweDaneError(
                f"Okres „{nazwa}” zaczyna się {data_od.isoformat()}, a poprzedni okres „{ostatni.nazwa}” "
                f"kończy się {ostatni.data_do.isoformat()}. Okresy mają przylegać bez luki: nowy zaczyna się "
                "dzień po poprzednim.",
                kod="ksiegi.okres_luka",
            )
    nastepne = [o for o in okresy if o.data_od > data_do]
    if nastepne:
        pierwszy = min(nastepne, key=lambda o: o.data_od)
        if pierwszy.data_od != data_do + timedelta(days=1):
            raise NieprawidloweDaneError(
                f"Okres „{nazwa}” kończy się {data_do.isoformat()}, a następny okres „{pierwszy.nazwa}” "
                f"zaczyna się {pierwszy.data_od.isoformat()}. Okresy mają przylegać bez luki.",
                kod="ksiegi.okres_luka",
            )


def otworz_okres_obrotowy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool = False,
    poczatek_roku_obrotowego: date | None = None,
    podstawa_zamkniecia: str | None = None,
    cfg: Konfiguracja | None = None,
) -> int:
    """Zakłada okres obrotowy jako parę dat.

    `pierwszy_po_zmianie_roku` oznacza okres, który po zmianie roku obrotowego trwa dłużej niż 12 miesięcy
    (najwyżej 23, art. 8 ust. 3 CIT); model odmawia, gdy długość się nie zgadza. `poczatek_roku_obrotowego`
    to początek przyjętego roku obrotowego, od którego liczy się „drugą połowę roku” pierwszego okresu.

    Okres obejmujący więcej niż `_NAJDLUZEJ_OKRES_MIESIECY` miesięcy odmawia przed zapisem. Okres dłuższy niż
    12 miesięcy wymaga `podstawa` (niepustego opisu, np. „pierwszy okres spółki od 1.07.2026”). Bez zmiany roku
    obrotowego wolno go tylko jako pierwszy okres spółki, który zaczyna się w drugiej połowie roku obrotowego i
    kończy się dokładnie z końcem roku następnego (art. 3 ust. 1 pkt 9 UoR). Pozostałych warunków tego przepisu
    program nie sprawdza, więc podstawa idzie do dziennika zdarzeń jako deklaracja człowieka.

    `cfg` daje datę powstania spółki (`zdarzenia_podmiotu.poczatek_spolki`). Bez `cfg` reguła pierwszego okresu
    nie zna tej daty i sprawdza jak dotychczas; adaptery, CLI i strona zawsze podają `cfg`.

    `podstawa_zamkniecia` (z `ksiegi.model.PODSTAWY_ZAMKNIECIA`) pozwala zakończyć okres w połowie miesiąca i zwalnia z
    wymogu końca z końcem roku następnego dla pierwszego okresu ponad 12 miesięcy."""
    podstawa_tekst = podstawa.strip() if podstawa is not None else None
    ksiegi_model.wymagaj_znanej_podstawy(podstawa_zamkniecia)
    _wymagaj_dlugosc_okresu(
        conn,
        nazwa=nazwa,
        data_od=data_od,
        data_do=data_do,
        podstawa_tekst=podstawa_tekst or None,
        okres_id=None,
        pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku,
        poczatek_roku_obrotowego=poczatek_roku_obrotowego,
        podstawa_zamkniecia=podstawa_zamkniecia,
        poczatek_spolki=_poczatek_spolki_dla_okresu(cfg, conn),
    )
    _wymagaj_bez_luki(conn, nazwa=nazwa, data_od=data_od, data_do=data_do)
    with operacja(conn, kontekst):
        return ksiegi_model.otworz_okres(
            conn,
            nazwa=nazwa,
            data_od=data_od,
            data_do=data_do,
            podstawa=podstawa_tekst or None,
            pierwszy_po_zmianie_roku=pierwszy_po_zmianie_roku,
            poczatek_roku_obrotowego=poczatek_roku_obrotowego,
            podstawa_zamkniecia=podstawa_zamkniecia,
        )


def _poczatek_spolki_dla_okresu(cfg: Konfiguracja | None, conn: sqlite3.Connection) -> date | None:
    """Data powstania spółki do reguły pierwszego okresu; `None` bez `cfg` albo bez śladu w KRS i configu."""
    if cfg is None:
        return None
    # Import w ciele funkcji, jak w `_wymagaj_roku_poprzedniego`: `zdarzenia_podmiotu` ciągnie łańcuch usług księgowych.
    from eliczydlo.uslugi import zdarzenia_podmiotu

    return zdarzenia_podmiotu.poczatek_spolki(cfg, conn)


def _wymagaj_dlugosc_okresu(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa_tekst: str | None,
    okres_id: int | None,
    pierwszy_po_zmianie_roku: bool,
    poczatek_roku_obrotowego: date | None,
    podstawa_zamkniecia: str | None,
    poczatek_spolki: date | None,
) -> None:
    """Odmowa przed zapisem, ta sama przy zakładaniu i przy poprawie: okres ponad `_NAJDLUZEJ_OKRES_MIESIECY`
    miesięcy, okres ponad 12 miesięcy bez podstawy i okres ponad 12 miesięcy bez zmiany roku obrotowego, który
    nie jest pierwszym okresem spółki z początkiem w drugiej połowie roku."""
    miesiace = miesiace_okresu(data_od, data_do)
    if miesiace > _NAJDLUZEJ_OKRES_MIESIECY:
        raise NieprawidloweDaneError(
            f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) obejmuje {miesiace} miesięcy, "
            f"a program przyjmuje najwyżej {_NAJDLUZEJ_OKRES_MIESIECY}. Sprawdź daty: literówka w roku to częsta "
            "przyczyna. Rok obrotowy trwa 12 pełnych miesięcy (art. 3 ust. 1 pkt 9 UoR).",
            kod="ksiegi.okres_za_dlugi",
        )
    if miesiace > _NAJDLUZEJ_OKRES_BEZ_PODSTAWY_MIESIECY and not podstawa_tekst:
        raise NieprawidloweDaneError(
            f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) obejmuje {miesiace} miesięcy, czyli "
            f"więcej niż {_NAJDLUZEJ_OKRES_BEZ_PODSTAWY_MIESIECY}. Art. 3 ust. 1 pkt 9 UoR dopuszcza taki okres "
            "tylko przy warunkach, których program nie sprawdzi sam. Podaj podstawę (--podstawa-dluzszego-okresu, "
            "w oknie i na stronie pole Podstawa), np. „pierwszy okres spółki od 1.07.2026”.",
            kod="ksiegi.okres_dlugi_bez_podstawy",
        )
    if miesiace > _NAJDLUZEJ_OKRES_BEZ_PODSTAWY_MIESIECY and not pierwszy_po_zmianie_roku:
        _wymagaj_pierwszy_okres_od_polowy_roku(
            conn,
            nazwa=nazwa,
            data_od=data_od,
            data_do=data_do,
            okres_id=okres_id,
            poczatek_roku_obrotowego=poczatek_roku_obrotowego,
            poczatek_spolki=poczatek_spolki,
            skrocony_podstawa=podstawa_zamkniecia is not None,
        )


def _wymagaj_pierwszy_okres_od_polowy_roku(
    conn: sqlite3.Connection,
    *,
    nazwa: str,
    data_od: date,
    data_do: date,
    okres_id: int | None,
    poczatek_roku_obrotowego: date | None,
    poczatek_spolki: date | None,
    skrocony_podstawa: bool,
) -> None:
    """Okres ponad 12 miesięcy bez zmiany roku obrotowego wolno tylko jako PIERWSZY okres spółki, który zaczyna się
    w drugiej połowie przyjętego roku obrotowego i kończy się z końcem roku następnego: taki pierwszy rok łączy się
    z następnym (art. 3 ust. 1 pkt 9 UoR). Każdy późniejszy okres ma najwyżej 12 miesięcy.

    `skrocony_podstawa`: okres ma podstawę zamknięcia ksiąg (art. 12 ust. 2 pkt 2–6 UoR), więc zamyka się
    wcześniej niż z końcem roku następnego i wtedy wystarczy, że nie wykracza poza ten koniec."""
    rok_start = ksiegi_model.poczatek_przyjetego_roku(data_od, poczatek_roku_obrotowego)
    druga_polowa = ksiegi_model.dodaj_miesiace(rok_start, 6)
    najpozniej = ksiegi_model.koniec_okresu_miesiecy(rok_start, 24)
    if poczatek_spolki is not None and poczatek_spolki < druga_polowa:
        raise NieprawidloweDaneError(
            f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) trwa ponad 12 miesięcy bez zmiany roku "
            f"obrotowego, a spółka powstała {poczatek_spolki.isoformat()}, czyli przed drugą połową roku "
            f"obrotowego ({druga_polowa.isoformat()}). Art. 3 ust. 1 pkt 9 UoR łączy z następnym rokiem tylko pierwszy "
            "okres spółki, która powstała w tej drugiej połowie. Okres ma najwyżej 12 miesięcy, chyba że to zmiana roku "
            "obrotowego: wtedy zaznacz „pierwszy po zmianie roku”.",
            kod="ksiegi.okres_dlugi_spolka_wczesniej",
        )
    wczesniejsze = [o for o in ksiegi_model.okresy(conn) if o.id != okres_id and o.data_od < data_od]
    koniec_ok = data_do <= najpozniej if skrocony_podstawa else data_do == najpozniej
    if not wczesniejsze and druga_polowa <= data_od and koniec_ok:
        return
    koniec = f"najpóźniej {najpozniej.isoformat()}" if skrocony_podstawa else f"dokładnie {najpozniej.isoformat()}"
    raise NieprawidloweDaneError(
        f"Okres „{nazwa}” ({data_od.isoformat()}–{data_do.isoformat()}) trwa ponad 12 miesięcy bez zmiany roku "
        "obrotowego. Program przyjmuje taki okres tylko jako pierwszy okres spółki, który zaczyna się w drugiej "
        f"połowie roku obrotowego (od {druga_polowa.isoformat()}) i kończy się {koniec} "
        "(art. 3 ust. 1 pkt 9 UoR). Późniejszy okres ma najwyżej 12 miesięcy.",
        kod="ksiegi.okres_dlugi_nie_pierwszy_od_polowy_roku",
    )


def popraw_okres_obrotowy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    nazwa: str,
    data_od: date,
    data_do: date,
    podstawa: str | None = None,
    pierwszy_po_zmianie_roku: bool | None = None,
    poczatek_roku_obrotowego: date | None = None,
    bez_poczatku_roku_obrotowego: bool = False,
    podstawa_zamkniecia: str | None = None,
    bez_podstawy_zamkniecia: bool = False,
    cfg: Konfiguracja | None = None,
) -> None:
    """Poprawia nazwę i daty okresu bez dekretów i powiązań (zamknięty albo z wierszami odmawia).

    Pola roku obrotowego bez wyboru zostają zapisane: `pierwszy_po_zmianie_roku=None` nie rusza flagi,
    `poczatek_roku_obrotowego=None` z `bez_poczatku_roku_obrotowego=False` nie rusza początku, a
    `bez_poczatku_roku_obrotowego=True` wraca do 1 stycznia. Walidacja długości jak przy zakładaniu (z tą samą regułą
    początku spółki, `cfg`); reszta (nakładanie, dziura, zamknięcie, powiązania) w modelu.
    Podstawa dłuższego okresu idzie do dziennika poprawy jako deklaracja człowieka.

    `podstawa_zamkniecia` ustawia przyczynę zamknięcia ksiąg, `bez_podstawy_zamkniecia=True` ją zdejmuje, a oba
    naraz odmawiają. Bez wyboru przyczyna zostaje zapisana."""
    podstawa_tekst = podstawa.strip() if podstawa is not None else None
    if podstawa_zamkniecia is not None and bez_podstawy_zamkniecia:
        raise NieprawidloweDaneError(
            "Podaj albo podstawę zamknięcia ksiąg, albo jej zdjęcie, nie oba naraz.",
            kod="ksiegi.okres_podstawa_sprzeczna",
        )
    ksiegi_model.wymagaj_znanej_podstawy(podstawa_zamkniecia)
    if poczatek_roku_obrotowego is not None and bez_poczatku_roku_obrotowego:
        raise NieprawidloweDaneError(
            "Podaj albo nowy początek roku obrotowego, albo jego wyczyszczenie, nie oba naraz.",
            kod="ksiegi.okres_poczatek_sprzeczny",
        )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    flaga = okres.pierwszy_po_zmianie_roku if pierwszy_po_zmianie_roku is None else pierwszy_po_zmianie_roku
    if bez_poczatku_roku_obrotowego:
        poczatek = None
    elif poczatek_roku_obrotowego is not None:
        poczatek = poczatek_roku_obrotowego
    else:
        poczatek = okres.poczatek_roku_obrotowego
    if bez_podstawy_zamkniecia:
        podstawa_zam = None
    elif podstawa_zamkniecia is not None:
        podstawa_zam = podstawa_zamkniecia
    else:
        podstawa_zam = okres.podstawa_zamkniecia
    _wymagaj_dlugosc_okresu(
        conn,
        nazwa=nazwa,
        data_od=data_od,
        data_do=data_do,
        podstawa_tekst=podstawa_tekst or None,
        okres_id=okres_id,
        pierwszy_po_zmianie_roku=flaga,
        poczatek_roku_obrotowego=poczatek,
        podstawa_zamkniecia=podstawa_zam,
        poczatek_spolki=_poczatek_spolki_dla_okresu(cfg, conn),
    )
    with operacja(conn, kontekst):
        ksiegi_model.popraw_okres(
            conn,
            okres_id,
            nazwa=nazwa,
            data_od=data_od,
            data_do=data_do,
            podstawa=podstawa_tekst or None,
            pierwszy_po_zmianie_roku=flaga,
            poczatek_roku_obrotowego=poczatek,
            podstawa_zamkniecia=podstawa_zam,
        )


def usun_okres_obrotowy(conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int) -> None:
    """Usuwa okres bez dekretów i powiązań; dziennik dostaje stan przed usunięciem."""
    with operacja(conn, kontekst):
        ksiegi_model.usun_okres(conn, okres_id)


def okresy(conn: sqlite3.Connection) -> list[OkresObrotowy]:
    """Czysty odczyt — bez koperty, bo nic nie mutuje."""
    return ksiegi_model.okresy(conn)


def zasiej_plan_kont(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    sciezka_seed: Path | None = None,
) -> int:
    """Zasiewa wzorcowy plan kont z pliku. Zwraca liczbę kont."""
    with operacja(conn, kontekst):
        return ksiegi_plan_kont.zasiej_plan_kont(
            conn, obowiazuje_od=obowiazuje_od, sciezka_seed=sciezka_seed
        )


def dodaj_konto(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    nazwa: str,
    rodzaj: RodzajKonta,
    typ_salda: TypSalda,
    obowiazuje_od: date,
    znacznik_jpk_kr: str | None = None,
) -> int:
    with operacja(conn, kontekst):
        return ksiegi_plan_kont.dodaj_konto(
            conn,
            numer=numer,
            nazwa=nazwa,
            rodzaj=rodzaj,
            typ_salda=typ_salda,
            obowiazuje_od=obowiazuje_od,
            znacznik_jpk_kr=znacznik_jpk_kr,
        )


def dodaj_regule_konta(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    sprzedawca_nip: str,
    konto_numer: str,
    prawo: PrawoDoOdliczenia,
    proporcja: Decimal | None = None,
    podstawa: PodstawaCzesciowego | None = None,
) -> int:
    """Zapisuje regułę konta kosztu zakupu spółki. Reguła podpowiada przy dekretacji i nigdy nie księguje sama."""
    uslugi_ksiegi_dokumenty.wymagaj_ksiegi_handlowe(cfg)
    # Spółka bez prawa do odliczenia (zwolnienie, brak rejestracji VAT) może mieć tylko „brak”: reguła z
    # odliczeniem podpowiadałaby VAT wbrew art. 88 ust. 4 ustawy o VAT. Status bierze się z dnia dzisiejszego.
    if prawo != "brak" and uslugi_zwolnienie_vat.prawo_domyslne_zakupu(cfg, conn, _dzis()) == "brak":
        raise KsiegiError(
            "Spółka nie ma prawa do odliczenia VAT (zwolnienie albo brak rejestracji), więc reguła konta może "
            "mieć tylko prawo „brak”.",
            kod="ksiegi.regula_konta_odliczenie",
        )
    with operacja(conn, kontekst), transakcja(conn):
        regula_id = ksiegi_reguly_konta.wstaw(
            conn,
            sprzedawca_nip=sprzedawca_nip,
            konto_numer=konto_numer,
            prawo=prawo,
            proporcja=proporcja,
            podstawa=podstawa,
            dzien=_dzis(),
        )
        core_dziennik.zapisz(
            conn,
            operacja="regula_konta_zakupu_dodana",
            encja="regula_konta_zakupu",
            encja_id=regula_id,
            dane_po={
                "sprzedawca_nip": znormalizuj_nip(sprzedawca_nip),
                "konto_numer": konto_numer,
                "prawo_do_odliczenia": prawo,
                "proporcja": None if proporcja is None else str(proporcja),
                "podstawa_czesciowego": podstawa,
            },
        )
    return regula_id


def usun_regule_konta(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, regula_id: int
) -> None:
    """Usuwa regułę konta kosztu zakupu; dziennik zostaje z jej stanem sprzed usunięcia."""
    uslugi_ksiegi_dokumenty.wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst), transakcja(conn):
        przed = next(
            (r for r in ksiegi_reguly_konta.reguly(conn).values() if r.id == regula_id), None
        )
        ksiegi_reguly_konta.usun(conn, regula_id)
        core_dziennik.zapisz(
            conn,
            operacja="regula_konta_zakupu_usunieta",
            encja="regula_konta_zakupu",
            encja_id=regula_id,
            dane_przed=None if przed is None else {
                "sprzedawca_nip": przed.sprzedawca_nip,
                "konto_numer": przed.konto_numer,
                "prawo_do_odliczenia": przed.prawo,
                "proporcja": None if przed.proporcja is None else str(przed.proporcja),
                "podstawa_czesciowego": przed.podstawa,
            },
        )


def pobierz_reguly_konta(
    cfg: Konfiguracja, conn: sqlite3.Connection
) -> list[ksiegi_reguly_konta.RegulaKonta]:
    """Zapisane reguły konta kosztu zakupu spółki po NIP sprzedawcy. Odczyt; poza spółką odmowa bramy."""
    uslugi_ksiegi_dokumenty.wymagaj_ksiegi_handlowe(cfg)
    return list(ksiegi_reguly_konta.reguly(conn).values())


def zamknij_konto(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    obowiazuje_do: date,
) -> None:
    with operacja(conn, kontekst):
        ksiegi_plan_kont.zamknij_konto(conn, numer=numer, obowiazuje_do=obowiazuje_do)


def ustaw_znacznik_jpk_kr(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    numer: str,
    znacznik: str | None,
) -> None:
    """Przypisuje kontu znacznik JPK_KR_PD — leniwie, kiedy
    właściciel ten znacznik pozna, a nie przy zakładaniu konta."""
    with operacja(conn, kontekst):
        ksiegi_plan_kont.ustaw_znacznik_jpk_kr(conn, numer=numer, znacznik=znacznik)


def ustaw_konto_sprawozdania(
    conn: sqlite3.Connection, *, kontekst: Kontekst, numer: str, jak: str
) -> None:
    """Konto dodane przez jednostkę idzie w bilansie i RZiS tam, gdzie konto wzorcowe `jak`."""
    with operacja(conn, kontekst):
        ksiegi_sprawozdanie.przypisz_konto(conn, numer=numer, jak=jak)


def konta(conn: sqlite3.Connection, *, na_dzien: date | None = None) -> list[Konto]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_plan_kont.konta(conn, na_dzien=na_dzien)


def zapisz_dekret_roboczy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
    numer_dowodu: str | None = None,
    data_dowodu: date | None = None,
) -> int:
    """Dekret roboczy — wolno mieć niezbilansowany, wolno poprawiać."""
    with operacja(conn, kontekst):
        return ksiegi_dziennik.utworz_dekret_roboczy(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
            numer_dowodu=numer_dowodu,
            data_dowodu=data_dowodu,
        )


def zatwierdz_dekret(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, dekret_id: int
) -> list[Path]:
    """Zatwierdza dekret roboczy. Niezbilansowany zostaje ODMÓWIONY.

    Zwraca pliki eksportu po zmianie. Zatwierdzenie zmienia dziennik i zestawienie okresu, więc
    eksport idzie tutaj, a nie do wołającego, który mógłby o nim zapomnieć."""
    with operacja(conn, kontekst):
        ksiegi_dziennik.zatwierdz_dekret(conn, dekret_id)
        return _eksport_po_dekrecie(cfg, conn, dekret_id)


def zaksieguj_dekret(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
    numer_dowodu: str | None = None,
    data_dowodu: date | None = None,
) -> int:
    """Dekret i jego zatwierdzenie w jednej operacji.

    Dekret niezbilansowany nie zostawia w bazie ANI JEDNEGO wiersza —
    ani dekretu roboczego, ani zapisu."""
    with operacja(conn, kontekst):
        return ksiegi_dziennik.zaksieguj(
            conn,
            data_operacji=data_operacji,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis,
            pozycje=pozycje,
            dokument_id=dokument_id,
            typ_dowodu=typ_dowodu,
            uzasadnienie_dowodu=uzasadnienie_dowodu,
            wykaz_dowodow=wykaz_dowodow,
            numer_dowodu=numer_dowodu,
            data_dowodu=data_dowodu,
        )


def stornuj_dekret(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> int:
    """Storno CZERWONE — jedyna metoda korekty w tym programie.

    Nazwa funkcji nie mówi „czerwonym", bo nie ma z czym tego mylić:
    storna czarnego nie ma jako ścieżki ani tutaj, ani w
    `ksiegi.dziennik`.

    Storno zdejmuje też to, co wisi na dekrecie (domknięcie otwartych rozrachunków,
    zdjęcie rozliczeń, których zapisem jest ten dekret, odpięcie listy płac, cofnięcie rozliczenia zaliczek
    przy stornie faktury końcowej), tą samą
    drogą co storno dokumentu (`ksiegi.dekretacja.stornuj_dekret`), więc CLI, okno
    i strona dają ten sam stan ksiąg. Rozrachunek z tego dekretu zdjęty choćby
    częściowo wpłatą albo zapłatą to odmowa przed zapisem."""
    # Rozliczenie zaliczki cofa storno dekretu faktury końcowej w tej samej transakcji (`_cofnij_rozliczenia_zaliczek`).
    # Storno dekretu zaliczki albo jej rozliczenia zdjąłoby dekret bez cofnięcia rozliczenia, więc odmowa wskazuje
    # tę czynność.
    _odmow_gdy_zaliczka_wiaze_dekret(conn, dekret_id)
    _odmow_gdy_wplata_do_usuniecia(conn, dekret_id)
    wplata = _wplata_dekretu(conn, dekret_id)
    opis_storna = opis
    if _zaplata_waluty_bez_roznicy(conn, dekret_id):
        opis_storna = f"{opis}. {_OSTRZEZENIE_ZAPLATY_BEZ_ROZNICY}"
    if wplata is not None:
        opis_storna = f"{opis_storna}. {_zdanie_wplata_zostaje(wplata.id)}"
    with operacja(conn, kontekst), transakcja(conn):
        _cofnij_rozliczenia_zaliczek(
            conn, koncowa_id=dekret_id, data_zaksiegowania=data_zaksiegowania, opis=opis
        )
        storno_id = ksiegi_dekretacja.stornuj_dekret(
            conn,
            dekret_id=dekret_id,
            data_zaksiegowania=data_zaksiegowania,
            opis=opis_storna,
        )
        conn.execute(
            "UPDATE wynagrodzenie_platnika_dra SET dekret_id = NULL, przyczyna_braku = ? WHERE dekret_id = ?",
            (f"dekret {dekret_id} stornowany", dekret_id),
        )
        if wplata is not None:
            core_dziennik.zapisz(
                conn,
                operacja="wplata_zostaje_po_stornie",
                encja="wplata",
                encja_id=wplata.id,
                dane_przed={"dekret_id": dekret_id},
                dane_po={"dekret_id": dekret_id, "storno_id": storno_id},
            )
        return storno_id


def _wplata_dekretu(conn: sqlite3.Connection, dekret_id: int) -> podatki_wplaty.Wplata | None:
    """Wpłata, której zapisem jest ten dekret, albo `None`. Wpłata wskazuje dekret przez `dekret_id`."""
    return next((w for w in podatki_wplaty.lista(conn) if w.dekret_id == dekret_id), None)


def _odmow_gdy_wplata_do_usuniecia(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Dekret wpłaty da się stornować tylko razem z usunięciem wpłaty, czyli przez jej rejestr.

    Gdy wpłatę da się usunąć, storno dekretu odmawia przed zapisem i wskazuje „Usuń wpłatę”. Gdy się nie da
    (zeznanie złożone po dacie wpłaty albo wpis KPiR), storno przechodzi, a wpłata zostaje z opisem w dzienniku.
    Potwierdzenie przelewu nie zalicza się do tych powodów: plik zostaje w rejestrze, a wpłata znika razem z nim.
    """
    wplata = _wplata_dekretu(conn, dekret_id)
    if wplata is None:
        return
    # Import w ciele funkcji: `uslugi.podatki` wraca do tego modułu.
    from eliczydlo.uslugi import podatki as uslugi_podatki

    try:
        uslugi_podatki._sprawdz_usuniecie_wplaty(conn, wplata)
    except NieprawidloweDaneError:
        return
    raise KsiegiError(
        f"Dekret {dekret_id} jest zapłatą wpłaty {wplata.id}. Usuń wpłatę w rejestrze wpłat: jej storno idzie "
        "razem z usunięciem. Dekret NIE został stornowany.",
        kod="ksiegi.dekret_wplaty",
    )


def zdanie_o_wplacie_po_stornie(conn: sqlite3.Connection, dekret_id: int) -> str | None:
    """Zdanie dla wpłaty, której dekret stornowano, a która dalej wskazuje ten dekret.

    Wpłata zostaje w rejestrze, gdy jej nie dało się usunąć, więc zapłatę trzeba zaksięgować ponownie. CLI, okno i strona
    dopisują to zdanie do komunikatu storna. `None`, gdy takiej wpłaty nie ma albo dekret nie jest stornowany."""
    wiersz = conn.execute(
        "SELECT w.id FROM wplata AS w JOIN dekret AS d ON d.id = w.dekret_id "
        "WHERE w.dekret_id = ? AND d.status = 'stornowany'",
        (dekret_id,),
    ).fetchone()
    return None if wiersz is None else _zdanie_wplata_zostaje(int(wiersz[0]))


def _zdanie_wplata_zostaje(wplata_id: int) -> str:
    """Zdanie w opisie storna i w dzienniku, gdy wpłata zostaje w rejestrze po stornie jej dekretu."""
    return f"Wpłata {wplata_id} zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie."


def _odmow_gdy_zaliczka_wiaze_dekret(conn: sqlite3.Connection, dekret_id: int) -> None:
    """Dekret zaliczki już rozliczonej albo dekret rozliczenia zaliczki stornuje się tylko przez storno faktury końcowej.

    Odmowa przed zapisem wskazuje fakturę końcową, bo jej storno cofa rozliczenie zaliczki w tej samej transakcji.
    """
    wiersz = conn.execute(
        "SELECT dekret_faktury_koncowej_id FROM zaliczka_zakupu "
        "WHERE (dekret_id = ? AND rozliczona_przez_faktura_id IS NOT NULL) OR dekret_rozliczenia_id = ? LIMIT 1",
        (dekret_id, dekret_id),
    ).fetchone()
    if wiersz is None:
        return
    koncowa_id = int(wiersz[0])
    raise KsiegiError(
        f"Dekret {dekret_id} jest częścią rozliczenia zaliczki od dostawcy. Stornuj dekret faktury końcowej "
        f"{koncowa_id} (`ksiegi dekret storno --dekret {koncowa_id} --data-ksiegowania RRRR-MM-DD`): storno tej faktury "
        "cofa rozliczenie zaliczki i dekrety rozliczeń w tej samej transakcji, a potem zaliczkę można stornować "
        "i zadekretować ponownie. Dekret NIE został stornowany.",
        kod="ksiegi.zaliczka_storno_odmowa",
    )


def _cofnij_rozliczenia_zaliczek(
    conn: sqlite3.Connection, *, koncowa_id: int, data_zaksiegowania: date, opis: str
) -> None:
    """Storno dekretu faktury końcowej cofa rozliczenie zaliczek, które ta faktura niesie.

    Każda zaliczka dostaje storno swojego dekretu rozliczenia i wraca do otwartych, a trzy kolumny
    `zaliczka_zakupu` zerowane są w tej samej transakcji co storno faktury. Dekret zaliczki i jej rozrachunek
    dostawcy zostają nietknięte, więc zaliczkę można stornować i zadekretować zwykłą drogą.
    """
    rozliczenia = conn.execute(
        "SELECT faktura_zakupu_id, dekret_rozliczenia_id FROM zaliczka_zakupu "
        "WHERE dekret_faktury_koncowej_id = ? ORDER BY faktura_zakupu_id",
        (koncowa_id,),
    ).fetchall()
    for zaliczka_id, rozliczenie_id in rozliczenia:
        ksiegi_dekretacja.stornuj_dekret(
            conn,
            dekret_id=int(rozliczenie_id),
            data_zaksiegowania=data_zaksiegowania,
            opis=f"Cofnięcie rozliczenia zaliczki: {opis}",
        )
        conn.execute(
            "UPDATE zaliczka_zakupu SET rozliczona_przez_faktura_id = NULL, "
            "dekret_faktury_koncowej_id = NULL, dekret_rozliczenia_id = NULL WHERE faktura_zakupu_id = ?",
            (zaliczka_id,),
        )


#: Zdanie w opisie storna zapłaty w walucie, która nie ma wiązania z dekretem różnicy (zapłaty sprzed migracji 0437).
_OSTRZEZENIE_ZAPLATY_BEZ_ROZNICY = (
    "Zapłata zobowiązania w walucie nie ma zapisanego dekretu różnicy kursowej (zapłaty zaksięgowane przed tą "
    "zmianą nie mają powiązania). Jeżeli przy niej zaksięgowano różnicę, jej dekret trzeba stornować osobno; "
    "program nie wskazuje go po kwocie."
)


def _zaplata_waluty_bez_roznicy(conn: sqlite3.Connection, dekret_id: int) -> bool:
    """Czy dekret jest zapłatą zobowiązania w walucie bez wiązania z dekretem różnicy kursowej.

    Zapłata zdejmuje rozrachunek faktury w walucie (`rozliczenie_rozrachunku`). Brak wiersza
    `dekret_roznicy_zaplaty` nie znaczy, że różnicy nie było: zapłata sprzed migracji 0437 go nie ma."""
    if conn.execute(
        "SELECT 1 FROM dekret_roznicy_zaplaty WHERE dekret_zaplaty_id = ?", (dekret_id,)
    ).fetchone() is not None:
        return False
    rozrachunki_ids = [
        int(wiersz[0])
        for wiersz in conn.execute(
            "SELECT DISTINCT rr.rozrachunek_id FROM rozliczenie_rozrachunku AS rr "
            "JOIN zapis AS z ON z.id = rr.zapis_id WHERE z.dekret_id = ?",
            (dekret_id,),
        ).fetchall()
    ]
    return any(
        ksiegi_rozrachunki.waluta_dekretu(
            conn, ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id).dekret_id
        )
        is not None
        for rozrachunek_id in rozrachunki_ids
    )


def zaksieguj_dekret_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    data_zaksiegowania: date,
    opis: str,
    pozycje: list[PozycjaDekretu],
    dokument_id: int | None = None,
    typ_dowodu: TypDowodu | None = None,
    uzasadnienie_dowodu: str | None = None,
    wykaz_dowodow: str | None = None,
    numer_dowodu: str | None = None,
    data_dowodu: date | None = None,
) -> tuple[int, list[Path]]:
    """`zaksieguj_dekret` i eksport po zmianie: drogą klientów (CLI, okno, strona, zdalne).

    Zwykłe `zaksieguj_dekret` nie eksportuje, bo wołają je testy i skrypty zasiewu, które składają
    własny zapis. Zapis dekretu od klienta zostawia `dane/eksport/` z księgą sprzed zapisu, więc klient
    woła tę funkcję."""
    dekret_id = zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=data_operacji,
        data_zaksiegowania=data_zaksiegowania,
        opis=opis,
        pozycje=pozycje,
        dokument_id=dokument_id,
        typ_dowodu=typ_dowodu,
        uzasadnienie_dowodu=uzasadnienie_dowodu,
        wykaz_dowodow=wykaz_dowodow,
        numer_dowodu=numer_dowodu,
        data_dowodu=data_dowodu,
    )
    return dekret_id, _eksport_po_dekrecie(cfg, conn, dekret_id)


def stornuj_dekret_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id: int,
    data_zaksiegowania: date,
    opis: str,
) -> tuple[int, list[Path]]:
    """`stornuj_dekret` i eksport po zmianie; ta sama droga klientów co `zaksieguj_dekret_i_eksportuj`.

    Storno dziedziczy datę operacji po dekrecie, więc leży w tym samym okresie i jeden eksport wystarcza."""
    storno_id = stornuj_dekret(
        conn,
        kontekst=kontekst,
        dekret_id=dekret_id,
        data_zaksiegowania=data_zaksiegowania,
        opis=opis,
    )
    return storno_id, _eksport_po_dekrecie(cfg, conn, storno_id)


def uzupelnij_dowod_dekretu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id: int,
    numer_dowodu: str,
    data_dowodu: date,
    typ_dowodu: TypDowodu,
) -> None:
    """Uzupełnia puste pola dowodu zatwierdzonego dekretu (`ksiegi.dziennik.uzupelnij_dowod`): numer, datę i typ.
    Kwoty, konta i daty dekretu zostają bez zmian; ślad to wpis w dzienniku zdarzeń."""
    with operacja(conn, kontekst):
        ksiegi_dziennik.uzupelnij_dowod(
            conn,
            dekret_id,
            numer_dowodu=numer_dowodu,
            data_dowodu=data_dowodu,
            typ_dowodu=typ_dowodu,
        )


def uzupelnij_dowod_dekretu_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    dekret_id: int,
    numer_dowodu: str,
    data_dowodu: date,
    typ_dowodu: TypDowodu,
) -> list[Path]:
    """`uzupelnij_dowod_dekretu` i eksport po zmianie: dowód stoi w dzienniku i w księgach, więc pliki za rok się zmieniają."""
    uzupelnij_dowod_dekretu(
        conn,
        kontekst=kontekst,
        dekret_id=dekret_id,
        numer_dowodu=numer_dowodu,
        data_dowodu=data_dowodu,
        typ_dowodu=typ_dowodu,
    )
    return _eksport_po_dekrecie(cfg, conn, dekret_id)


def _eksport_po_dekrecie(cfg: Konfiguracja, conn: sqlite3.Connection, dekret_id: int) -> list[Path]:
    """Eksport roku `data_operacji` dekretu. Okres obrotowy dekretu wyznacza ta data (`dziennik.zaksieguj`),
    a `eksportuj_po_zmianie` zapisuje każdy okres obejmujący dany rok, więc dziennik i zestawienie okresu
    dekretu trafiają do `dane/eksport/`."""
    wiersz = conn.execute("SELECT data_operacji FROM dekret WHERE id = ?", (dekret_id,)).fetchone()
    return eksportuj_po_zmianie(cfg, conn, date.fromisoformat(wiersz[0]).year)


def dekrety_okresu(conn: sqlite3.Connection, okres_id: int) -> list[sqlite3.Row]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_dziennik.dekrety_okresu(conn, okres_id)


def daty_dekretow(
    conn: sqlite3.Connection, okres_id: int, data_od: date, data_do: date
) -> list[sqlite3.Row]:
    """Czysty odczyt dekretów o dacie operacji w przedziale, bez `nr_w_dzienniku` — bez koperty."""
    return ksiegi_dziennik.daty_dekretow(conn, okres_id, data_od, data_do)


# ---------------------------------------------------------------------
# Odczyty ksiąg: księga główna, obroty i salda
#
# Wszystkie CZYSTE — bez koperty `operacja`, bo nie mutują niczego, a
# koperta jest bramą MUTACJI: stempluje `command_id` i zapisuje ślad w
# dzienniku zdarzeń. Zawinięcie w nią odczytu zaśmiecałoby dziennik
# wpisami o czytaniu i zamazywało to, po co on jest — odpowiedź na
# pytanie, kto i czym zmienił księgę. Sprawdzenie tożsamości podmiotu
# nie znika przez to z drogi: baza otwierana jest przez `core.db`, a ta
# odmawia otwarcia cudzej.
#
# Zrzuty ksiąg do `dane/eksport/` też są tutaj odczytami: piszą plik na
# dysk, a nie do bazy. Od składa je `uslugi.eksport
# .eksportuj_po_zmianie`, rozgałęziona po `prowadzi_ksiegi_handlowe` —
# do stało w tym miejscu zdanie, że nowego składnika celowo nie
# dostaje, i po przestało być prawdą.
#
# WYJĄTKIEM jest `eksportuj_sprawozdanie` na końcu tego modułu: ono
# MUTUJE (wpis `sprawozdanie_eksport` w `dziennik_zdarzen` przy każdym
# nadpisaniu wydruku) i dlatego jako jedyny eksport stoi w kopercie
# `operacja`. Powód jest w jego docstringu.
# ---------------------------------------------------------------------


def saldo_konta(
    conn: sqlite3.Connection,
    *,
    konto_numer: str,
    na_dzien: date,
    z_analityka: bool = False,
) -> Decimal:
    """Saldo konta na dzień, ze znakiem (dodatnie Wn, ujemne Ma)."""
    return ksiegi_ksiega_glowna.saldo_konta(
        conn, konto_numer=konto_numer, na_dzien=na_dzien, z_analityka=z_analityka
    )


def ksiega_glowna(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    konto_numer: str,
    na_dzien: date | None = None,
    z_analityka: bool = False,
) -> KsiegaKonta:
    """Zapisy konta w okresie, chronologicznie, z saldem narastającym."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return ksiegi_ksiega_glowna.ksiega_konta(
        conn,
        konto_numer=konto_numer,
        okres=okres,
        na_dzien=na_dzien,
        z_analityka=z_analityka,
    )


def obroty_i_salda(
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    na_dzien: date | None = None,
    syntetycznie: bool = False,
) -> ZestawienieObrotowISald:
    """Zestawienie obrotów i sald okresu.

    Kontrola sum NIE jest tu wołana. Wołający — CLI, ekran, test —
    dostaje zestawienie razem z metodą `sprawdz` i decyduje, czy
    niezgodność ma zatrzymać jego pracę, czy zostać pokazana jako to,
    czym jest: dowodem, że do księgi trafiła kwota z pominięciem
    zatwierdzenia dekretu. Odmowa wewnątrz odczytu odebrałaby drugą
    możliwość, a to ona jest tą, w której zestawienie się przydaje."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    return ksiegi_obroty_salda.zestawienie(
        conn, okres=okres, na_dzien=na_dzien, syntetycznie=syntetycznie
    )


def _nazwa_podmiotu(conn: sqlite3.Connection) -> str:
    """Nazwa jednostki z podmiotu. Bez niej żadna księga nie jest oznaczona (UoR art. 13 ust. 4 pkt 1)."""
    podmiot = conn.execute("SELECT nazwa FROM podmiot WHERE id = 1").fetchone()
    if podmiot is None:
        raise KsiegiError(
            "Brak danych podmiotu: księga musi nieść nazwę jednostki "
            "(UoR art. 13 ust. 4 pkt 1). Uzupełnij dane podmiotu.",
            kod="ksiegi.podmiot_brak",
        )
    return str(podmiot[0])


def naglowek_ksiegi(
    conn: sqlite3.Connection, *, nazwa_ksiegi: str, okres_od: date, okres_do: date
) -> ksiegi_eksport.NaglowekKsiegi:
    """Oznaczenie pliku ksiąg: nazwa jednostki z podmiotu i program z wersji.

    Jedno miejsce dla wszystkich eksportów CSV ksiąg, żeby zestawienie, księga
    konta i dziennik nie mogły oznaczać się inaczej (UoR art. 13 ust. 4 pkt 1 i 2)."""
    return ksiegi_eksport.NaglowekKsiegi(
        nazwa_jednostki=_nazwa_podmiotu(conn),
        nazwa_ksiegi=nazwa_ksiegi,
        okres_od=okres_od,
        okres_do=okres_do,
        nazwa_programu=f"eLiczydło {wersja_programu}",
    )


def eksportuj_zestawienie(
    cfg: Konfiguracja, conn: sqlite3.Connection, zestawienie: ZestawienieObrotowISald
) -> Path:
    """Zrzut zestawienia obrotów i sald do `dane/eksport/`, z nagłówkiem księgi."""
    katalog = cfg.sciezka("eksport")
    naglowek = naglowek_ksiegi(
        conn,
        nazwa_ksiegi="Zestawienie obrotów i sald",
        okres_od=zestawienie.od,
        okres_do=zestawienie.na_dzien,
    )
    return ksiegi_eksport.eksportuj_zestawienie(
        zestawienie,
        katalog / ksiegi_eksport.nazwa_pliku_zestawienia(zestawienie),
        naglowek,
    )


def eksportuj_ksiege_glowna(cfg: Konfiguracja, conn: sqlite3.Connection, ksiega: KsiegaKonta) -> Path:
    """Zrzut księgi jednego konta do `dane/eksport/`, z nagłówkiem księgi."""
    katalog = cfg.sciezka("eksport")
    naglowek = naglowek_ksiegi(
        conn,
        nazwa_ksiegi=f"Księga główna, konto {ksiega.konto.numer}",
        okres_od=ksiega.od,
        okres_do=ksiega.do,
    )
    return ksiegi_eksport.eksportuj_ksiege_konta(
        ksiega, katalog / ksiegi_eksport.nazwa_pliku_ksiegi(ksiega), naglowek
    )


def ustal_osobe_ksiag(conn: sqlite3.Connection, *, kontekst: Kontekst, nazwa: str, od: date) -> None:
    """Wskazuje osobę odpowiedzialną za zapisy od dnia `od` (UoR art. 14 ust. 4).

    Bez niej każdy nowy dekret jest odmawiany, więc to pierwsze polecenie
    świeżej księgi."""
    with operacja(conn, kontekst):
        ksiegi_osoba.ustal(conn, nazwa=nazwa, od=od)


def osoby_ksiag(conn: sqlite3.Connection) -> list[ksiegi_osoba.OsobaKsiag]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_osoba.historia(conn)


def eksportuj_wydruk_dziennika(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    data_sporzadzenia: date,
) -> Path:
    """Wydruk dziennika okresu do `20_BIEZACE/{rok}/ksiegi/`, ze śladem w dzienniku zdarzeń.

    Wydruk nadpisuje poprzedni plik tego samego okresu w trybie `"w"`, więc
    nadpisanie idzie do `dane_przed`, tak jak przy sprawozdaniu: druga wersja
    wydruku to inny dokument, a bez śladu nie wiadomo, która wyszła."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    wiersze = ksiegi_eksport.wiersze_dziennika(conn, okres)
    podmiot = conn.execute("SELECT nazwa FROM podmiot WHERE id = 1").fetchone()
    if podmiot is None:
        raise KsiegiError(
            "Brak danych podmiotu: wydruk dziennika musi nieść nazwę jednostki "
            "(UoR art. 13 ust. 4 pkt 1). Uzupełnij dane podmiotu.",
            kod="ksiegi.podmiot_brak",
        )
    wydruk = ksiegi_eksport.przygotuj_wydruk_dziennika(
        wiersze,
        okres=okres,
        nazwa_jednostki=str(podmiot["nazwa"]),
        nazwa_programu=f"eLiczydło {wersja_programu}",
        data_sporzadzenia=data_sporzadzenia,
    )
    katalog = cfg.sciezka("biezace") / str(okres.data_do.year) / "ksiegi"
    sciezka = katalog / ksiegi_eksport.nazwa_pliku_wydruku_dziennika(okres)
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="dziennik_wydruk",
                encja="dziennik",
                sciezka=sciezka,
                bajty=ksiegi_eksport.tekst_wydruku_dziennika(wydruk).encode("utf-8"),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "okres_id": okres.id,
                    "strony": len(wydruk.strony),
                    "suma_wn": str(wydruk.suma_wn),
                    "suma_ma": str(wydruk.suma_ma),
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka


# ---------------------------------------------------------------------
# Rozrachunki
#
# Podział na mutacje i odczyty jest ten sam, co wyżej: koperta
# `operacja` obejmuje WYŁĄCZNIE to, co zmienia bazę. Rozrachunki mają
# tu jednak własną osobliwość, którą warto nazwać: `rozlicz_rozrachunek`
# NIE księguje niczego. Wpłata trafia do ksiąg dekretem — osobną,
# wcześniejszą operacją — a rozliczenie tylko WSKAZUJE, którego długu ten
# dekret dotyczył. Dlatego mutacją jest, ale mutacją powiązania: obroty,
# salda i bilans wychodzą z niej nietknięte.
# ---------------------------------------------------------------------


def konto_rozrachunkowe_kontrahenta(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    nip: str,
    obowiazuje_od: date,
    konto_syntetyczne: str = ksiegi_rozrachunki.KONTO_ODBIORCY,
    nazwa: str | None = None,
) -> str:
    """Numer konta analitycznego kontrahenta (`200.<NIP>`), zakładając je
    przy pierwszym użyciu. Idempotentna."""
    with operacja(conn, kontekst):
        return ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
            conn,
            nip=nip,
            obowiazuje_od=obowiazuje_od,
            konto_syntetyczne=konto_syntetyczne,
            nazwa=nazwa,
        )


def otworz_rozrachunek(
    conn: sqlite3.Connection, *, kontekst: Kontekst, zapis_id: int, termin: date
) -> int:
    """Nazywa zapis rozrachunkiem i dopisuje mu termin płatności."""
    with operacja(conn, kontekst):
        return ksiegi_rozrachunki.otworz_rozrachunek(
            conn, zapis_id=zapis_id, termin=termin
        )


def rozlicz_rozrachunek(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rozrachunek_id: int,
    zapis_id: int,
    kwota: Decimal | None = None,
    wyciag_pozycja_id: int | None = None,
) -> int:
    """Zdejmuje z rozrachunku część albo całość kwoty. `kwota=None` znaczy
    „ile się da" — mniejszą z dwóch pozostałych wielkości.

    Zapis dekretu storna odmawia tu, przed rozliczeniem: ręczne rozliczenie nie zastępuje domknięcia
    z `stornuj_dekret`, które wykonuje się razem ze stornem."""
    with operacja(conn, kontekst):
        if zapis_z_dekretu_storna(conn, zapis_id):
            raise KsiegiError(
                f"Zapis {zapis_id} należy do dekretu storna. Storno już zdjęło dług z rozrachunku przy "
                "domknięciu dekretu, a ręczne rozliczenie tym zapisem zdjęłoby go drugi raz. Wybierz wpłatę "
                "albo zapis z listy zapisów do rozliczenia.",
                kod="ksiegi.zapis_storna",
            )
        waluta_pozycji = (
            None
            if wyciag_pozycja_id is None
            else uslugi_ksiegi_dokumenty.waluta_pozycji_wyciagu(conn, wyciag_pozycja_id)
        )
        return ksiegi_rozrachunki.rozlicz(
            conn,
            rozrachunek_id=rozrachunek_id,
            zapis_id=zapis_id,
            kwota=kwota,
            wyciag_pozycja_id=wyciag_pozycja_id,
            waluta_pozycji=waluta_pozycji,
        )


def cofnij_rozliczenie(
    conn: sqlite3.Connection, *, kontekst: Kontekst, rozliczenie_id: int
) -> None:
    """Usuwa powiązanie rozliczenia. Nie rusza ani jednego zapisu."""
    with operacja(conn, kontekst):
        ksiegi_rozrachunki.cofnij_rozliczenie(conn, rozliczenie_id=rozliczenie_id)


def rozrachunki(
    conn: sqlite3.Connection,
    *,
    na_dzien: date | None = None,
    nip: str | None = None,
    rodzaj: RodzajRozrachunku | None = None,
    konto_syntetyczne: str | None = None,
    tylko_otwarte: bool = False,
) -> list[Rozrachunek]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozrachunki(
        conn,
        na_dzien=na_dzien,
        nip=nip,
        rodzaj=rodzaj,
        konto_syntetyczne=konto_syntetyczne,
        tylko_otwarte=tylko_otwarte,
    )


def rozrachunek(conn: sqlite3.Connection, rozrachunek_id: int) -> Rozrachunek:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozrachunek(conn, rozrachunek_id)


def rozliczenia_rozrachunku(
    conn: sqlite3.Connection, rozrachunek_id: int
) -> list[Rozliczenie]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.rozliczenia(conn, rozrachunek_id)


def zapisy_do_rozliczenia(
    conn: sqlite3.Connection,
) -> list[ksiegi_rozrachunki.ZapisDoRozliczenia]:
    """Czysty odczyt — bez koperty."""
    return ksiegi_rozrachunki.zapisy_do_rozliczenia(conn)


def wiekowanie(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    rodzaj: RodzajRozrachunku,
    konto_syntetyczne: str | None = None,
) -> Wiekowanie:
    """Czysty odczyt — bez koperty.

    Progi wiekowania celowo NIE są tu argumentem: są zwyczajowe, a nie
    ustawowe, i miejscem na ich zmianę jest wołanie modułu domenowego
    przez kogoś, kto wie, po co je zmienia — nie parametr, który każdy
    ekran ustawi po swojemu i zestawienia przestaną być porównywalne."""
    return ksiegi_rozrachunki.wiekowanie(
        conn, na_dzien=na_dzien, rodzaj=rodzaj, konto_syntetyczne=konto_syntetyczne
    )


def zgodnosc_rozrachunkow_z_ksiega(
    conn: sqlite3.Connection,
    *,
    na_dzien: date,
    konto_syntetyczne: str,
) -> ZgodnoscZKsiega:
    """Kotwica rozrachunków: suma otwartych = saldo konta.

    Jak przy zestawieniu obrotów i sald, kontrola NIE jest tu wołana —
    wołający dostaje wynik z metodą `sprawdz` i sam decyduje, czy
    różnica ma zatrzymać jego pracę, czy zostać pokazana jako to, czym
    jest: kwotą na koncie rozrachunkowym, do której żaden rozrachunek się
    nie przyznaje."""
    return ksiegi_rozrachunki.zgodnosc_z_ksiega(
        conn, na_dzien=na_dzien, konto_syntetyczne=konto_syntetyczne
    )


def pozycje_wyciagu_bez_rozliczenia(
    conn: sqlite3.Connection, *, od: date | None = None, do: date | None = None
) -> list[PozycjaWyciaguDoRozliczenia]:
    """Pozycje wyciągu dopasowane przez bank, których żadne rozliczenie
    rozrachunku jeszcze nie użyło. Czysty odczyt — i czytelnik
    `bank.dopasowanie`, bez zmian w `bank/**`."""
    return ksiegi_rozrachunki.pozycje_wyciagu_bez_rozliczenia(conn, od=od, do=do)


# ---------------------------------------------------------------------
# Bilans otwarcia, kapitały i amortyzacja bilansowa
#
# Podział na mutacje i odczyty ten sam, co wyżej. Warto nazwać jedną
# rzecz, której z nazw funkcji nie widać: `zaksieguj_odpis_
# amortyzacyjny` jest mutacją PODWÓJNĄ — księguje dekret ORAZ dopisuje
# ratę do ewidencji środków trwałych. Obie w jednej transakcji modułu
# domenowego, więc koperta obejmuje je razem; rozdzielenie ich na dwie
# operacje dałoby stan pośredni, w którym księga zna koszt, a ewidencja
# nie zna odpisu — czyli wartość netto składnika zawyżoną o ratę.
# ---------------------------------------------------------------------


def wprowadz_bilans_otwarcia(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    pozycje: list[PozycjaBilansuOtwarcia],
    opis: str = "Bilans otwarcia",
) -> int:
    """Bilans otwarcia jako pierwszy dekret spółki (kapitał zakładowy po
    stronie Ma). Zwraca identyfikator dekretu.

    Analogiczna czynność do remanentu początkowego podmiotu na KPiR i
    stojąca w liście czynności właściciela w tym samym miejscu
    (`uslugi.inicjacja`). Analogiczna, a nie ta sama: spółka nie ma
    pozycji 1 KPiR, tylko bilans — i nie ma jednej kwoty, tylko tyle
    pozycji, ile kont wchodzi w okres z saldem."""
    with operacja(conn, kontekst):
        return ksiegi_bilans_otwarcia.wprowadz_bilans_otwarcia(
            conn, okres_id=okres_id, pozycje=pozycje, opis=opis
        )


def wprowadz_bilans_otwarcia_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    pozycje: list[PozycjaBilansuOtwarcia],
    opis: str = "Bilans otwarcia",
) -> int:
    """`wprowadz_bilans_otwarcia` i eksport po zmianie: drogą klientów (CLI, okno, strona).

    Bilans otwarcia to pierwszy dekret spółki, więc bez eksportu `dane/eksport/` nie pokazuje salda otwarcia."""
    dekret_id = wprowadz_bilans_otwarcia(
        conn, kontekst=kontekst, okres_id=okres_id, pozycje=pozycje, opis=opis
    )
    _eksport_po_dekrecie(cfg, conn, dekret_id)
    return dekret_id


def ustal_stawke_amortyzacji_bilansowej(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    stawka: Decimal,
    umorzenie_poczatkowe: Decimal | None = None,
) -> None:
    """Wpisuje składnikowi roczną stawkę amortyzacji BILANSOWEJ i, gdy podano, umorzenie sprzed ksiąg.

    Program nie podstawia jej ze stawki podatkowej, choćby polityka
    rachunkowości spółki kazała wpisać tę samą liczbę —
    równość obu stawek jest daną, a nie regułą kodu. Umorzenia także nie podstawia."""
    with operacja(conn, kontekst):
        ksiegi_amortyzacja.ustal_stawke_bilansowa(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            stawka=stawka,
            umorzenie_poczatkowe=umorzenie_poczatkowe,
        )


def plan_amortyzacji(
    conn: sqlite3.Connection, srodek_trwaly_id: int
) -> tuple[RataAmortyzacji, ...]:
    """Harmonogram odpisów składnika: rata bilansowa i podatkowa w jednym
    wierszu, z oznaczeniem rat już zaksięgowanych. Czysty odczyt — plan
    jest liczony, nie przechowywany."""
    return ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_trwaly_id)


def zaksieguj_odpis_amortyzacyjny(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    miesiac: str,
    data_zaksiegowania: date | None = None,
) -> WynikOdpisu:
    """Miesięczna rata amortyzacji bilansowej: dekret Wn 400 / Ma 070
    (albo 075 dla WNiP) plus wiersz w ewidencji środków trwałych.

    Samochód osobowy: odpis podatkowy ponad limit z art. 16 ust. 1 pkt 4 CIT nie jest kosztem,
    więc jego nadwyżka trafia do ewidencji różnic jako nkup, w tej samej transakcji co dekret.
    Dane samochodu (napęd, emisja CO2) muszą być wpisane PRZED odpisem: brak danych odmawia,
    zanim cokolwiek zapisze się w księgach. Gdy nkup z limitu wychodzi większy od zera, wynik niesie ostrzeżenie
    o ręcznych nkup bez numeru dekretu w tym okresie, bo to mogą być te same pieniądze dopisane drugi raz."""
    if _MIESIAC.fullmatch(miesiac) is None:
        raise NieprawidloweDaneError(
            f"Miesiąc {miesiac!r} w formacie RRRR-MM, np. 2027-01.", kod="ksiegi.miesiac_zly_format"
        )
    zdanie = kpir_srodki_trwale.komunikat_odpisu_przyszlego_miesiaca(miesiac, _dzis().strftime("%Y-%m"))
    if zdanie is not None:
        raise KsiegiError(zdanie, kod="ksiegi.odpis_przyszly_miesiac")
    with operacja(conn, kontekst), transakcja(conn):
        samochod = _samochod_do_limitu(conn, srodek_trwaly_id, miesiac)
        klucz: str | None = None
        dzien: date | None = None
        okres: OkresObrotowy | None = None
        if samochod is not None:
            klucz = podatki_cit.klucz_limitu_samochodu(
                samochod["naped_samochodu"],
                samochod["emisja_co2"],
                date.fromisoformat(samochod["data_przyjecia"]),
            )
            rok, numer = int(miesiac[:4]), int(miesiac[5:7])
            dzien = date(rok, numer, calendar.monthrange(rok, numer)[1])
            okres = ksiegi_model.okres_dla_daty(conn, dzien)
            if okres is None:
                raise KsiegiError(
                    f"Dzień {dzien.isoformat()} nie należy do żadnego okresu obrotowego, "
                    "więc nkup z limitu odpisu nie ma gdzie wejść.",
                    kod="ksiegi.okres_nieznany",
                )
        # Odpis już zaksięgowany dostaje odmowę o odpisie w księgach (niżej, przy `ksiegi_amortyzacja.zaksieguj_odpis`),
        # a nie o braku reguly: ta sprawdzana jest dopiero dla miesiąca, którego odpisu jeszcze nie ma.
        if (
            samochod is not None
            and klucz is not None
            and dzien is not None
            and not rejestr_regul.obowiazuje_klucz(klucz, dzien)
            and not _odpis_zaksiegowany(conn, srodek_trwaly_id, miesiac)
        ):
            raise KsiegiError(
                f"Za {miesiac} program nie ma limitu samochodu osobowego: reguły limitu w programie zaczynają się od "
                "1.01.2026. Odpis bez limitu nie wejdzie do ewidencji różnic, więc nie księguje się go. "
                "Nadwyżkę trzeba policzyć poza programem.",
                kod="ksiegi.limit_bez_reguly",
            )
        wynik = ksiegi_amortyzacja.zaksieguj_odpis(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            miesiac=miesiac,
            data_zaksiegowania=data_zaksiegowania,
        )
        ostrzezenie: str | None = None
        if samochod is not None and klucz is not None and dzien is not None and okres is not None:
            if _ujmij_nkup_z_limitu_odpisu(
                conn,
                wynik=wynik,
                wartosc_samochodu=Decimal(str(samochod["wartosc_poczatkowa"])),
                klucz=klucz,
                dzien=dzien,
                okres_id=okres.id,
            ):
                ostrzezenie = _ostrzezenie_recznych_nkupow(conn, okres.id)
        return replace(wynik, ostrzezenie=ostrzezenie)


def zaksieguj_odpis_amortyzacyjny_i_eksportuj(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    miesiac: str,
    data_zaksiegowania: date | None = None,
) -> WynikOdpisu:
    """`zaksieguj_odpis_amortyzacyjny` i eksport po zmianie: ta sama droga klientów co `zaksieguj_dekret_i_eksportuj`."""
    wynik = zaksieguj_odpis_amortyzacyjny(
        conn,
        kontekst=kontekst,
        srodek_trwaly_id=srodek_trwaly_id,
        miesiac=miesiac,
        data_zaksiegowania=data_zaksiegowania,
    )
    _eksport_po_dekrecie(cfg, conn, wynik.dekret_id)
    return wynik


def _ostatni_dzien_miesiaca(miesiac: str) -> date:
    rok, numer = int(miesiac[:4]), int(miesiac[5:7])
    return date(rok, numer, calendar.monthrange(rok, numer)[1])


def _odpis_zaksiegowany(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? AND miesiac = ? LIMIT 1",
            (srodek_trwaly_id, miesiac),
        ).fetchone()
        is not None
    )


def _samochod_do_limitu(conn: sqlite3.Connection, srodek_trwaly_id: int, miesiac: str) -> sqlite3.Row | None:
    """Wiersz składnika, jeśli jest samochodem osobowym z limitem odpisu za `miesiac`, inaczej `None`."""
    conn.row_factory = sqlite3.Row
    wiersz: sqlite3.Row | None = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None:
        return None
    osobowy = kpir_kst.odpowiedz_samochod_osobowy(wiersz["kst"], wiersz["kategoria_samochodu"], wiersz["samochod_osobowy"])
    if osobowy is None:
        # Bez odpowiedzi nie wiadomo, czy limit obowiązuje. Poniżej najniższego limitu każda odpowiedź daje pełny
        # koszt, więc odpis idzie bez limitu. Powyżej, albo gdy na ten miesiąc nie ma reguły limitu, odpis odmawia przed
        # zapisem, bo odpowiedź decyduje o kosztach, a program nie zgaduje limitu.
        najnizszy = podatki_cit.najnizszy_limit_samochodu(
            date.fromisoformat(wiersz["data_przyjecia"]), _ostatni_dzien_miesiaca(miesiac)
        )
        if najnizszy is not None and Decimal(str(wiersz["wartosc_poczatkowa"])) <= najnizszy:
            return None
        raise KsiegiError(
            f"Składnik {srodek_trwaly_id} (KŚT 745) nie ma odpowiedzi, czy samochód jest osobowy, więc limit odpisu "
            "nie wie, czy obowiązuje. Podaj napęd dla samochodu osobowego (`ksiegi amortyzacja samochod --srodek "
            f"{srodek_trwaly_id} --naped ...`) albo `srodki-trwale uzupelnij --id {srodek_trwaly_id} "
            "--kategoria-samochodu nie_osobowy --rok-eksportu RRRR` dla samochodu nieosobowego.",
            kod="ksiegi.samochod_bez_odpowiedzi",
        )
    if not osobowy:
        return None
    return wiersz


def _ujmij_nkup_z_limitu_odpisu(
    conn: sqlite3.Connection,
    *,
    wynik: WynikOdpisu,
    wartosc_samochodu: Decimal,
    klucz: str,
    dzien: date,
    okres_id: int,
) -> bool:
    """Nadwyżka odpisu podatkowego ponad limit trafia do ewidencji różnic jako nkup.

    Limit liczy się od odpisu PODATKOWEGO tego miesiąca (rata podatkowa), bo to ona jest
    kosztem w art. 16 ust. 1 pkt 4. Korekta bilansowa − podatkowa jest osobnym wpisem
    (`korekty_amortyzacji`), więc ta sama kwota nie wchodzi do dochodu dwa razy.
    Zwraca `True`, gdy nkup został zapisany, a `False`, gdy nadwyżki nie ma."""
    nadwyzka = _nadwyzka_odpisu(
        conn,
        srodek_trwaly_id=wynik.srodek_trwaly_id,
        miesiac=wynik.miesiac,
        wartosc_samochodu=wartosc_samochodu,
        klucz=klucz,
        dzien=dzien,
    )
    if nadwyzka.nkup <= Decimal("0"):
        return False
    podatki_cit.zapisz_roznice(
        conn,
        okres_id=okres_id,
        data_ujecia=dzien,
        rodzaj="nkup",
        kwota=nadwyzka.nkup,
        opis=(
            f"Odpis {wynik.miesiac} powyżej limitu samochodu osobowego: odpis podatkowy "
            f"{formatuj_kwote(nadwyzka.odpis_podatkowy)} zł, koszt {formatuj_kwote(nadwyzka.koszt)} zł "
            f"(składnik {wynik.srodek_trwaly_id})"
        ),
        podstawa_prawna=PODSTAWA_NKUP_LIMIT_ODPISU,
        dekret_id=wynik.dekret_id,
    )
    return True


#: Ile ręcznych nkup bez dekretu zdanie wymienia z numerem, datą, kwotą i opisem. Reszta idzie liczbą,
#: żeby zdanie nie rosło z każdym wierszem w okresie.
_ILE_RECZNYCH_W_ZDANIU = 5


def _opis_recznego(r: RecznyNkup) -> str:
    return f"wiersz nr {r.roznica_id} ({r.data_ujecia:%d.%m.%Y}, {formatuj_kwote(r.kwota)} zł, {r.opis})"


#: Droga dla innego kosztu: wiersz usuwa się i wpisuje ponownie z potwierdzeniem, a odczyt przestaje go wymieniać.
_DROGA_INNEGO_KOSZTU = (
    "Jeżeli to inny koszt, usuń ten wiersz i wpisz go ponownie bez numeru dekretu: "
    f"{TEKST_POTWIERDZENIA_INNEGO_KOSZTU}; wtedy program przestanie go wymieniać."
)


def _pokazane_reczne(
    reczne: tuple[RecznyNkup, ...],
) -> tuple[tuple[RecznyNkup, ...], tuple[RecznyNkup, ...]]:
    """Najnowsze wiersze do wymienienia i reszta. Odczyt zwraca je już od najnowszego."""
    return reczne[:_ILE_RECZNYCH_W_ZDANIU], reczne[_ILE_RECZNYCH_W_ZDANIU:]


def _usun_polecenie(pokazane: tuple[RecznyNkup, ...]) -> str:
    """Wskazanie wiersza, który jest tą samą nadwyżką: jeden wiersz z numerem, kilka z numerem z listy."""
    if len(pokazane) == 1:
        return f"usuń go (`cit roznica usun --id {pokazane[0].roznica_id}`)"
    return "usuń ten wiersz, który nią jest (`cit roznica usun --id NUMER`, gdzie NUMER to nr wiersza z listy)"


def _reszta_reczne(reszta: tuple[RecznyNkup, ...]) -> str:
    """Starsze wiersze, których nie ma w zdaniu: ich liczba i miejsce w `cit roznica lista` dla każdego okresu."""
    if not reszta:
        return ""
    okresy = sorted({r.okres_id for r in reszta})
    komendy = " albo ".join(f"`cit roznica lista --okres {okres}`" for okres in okresy)
    return (
        f"; pozostałe starsze, których jest {len(reszta)}, zobaczysz w {komendy} "
        "albo w ewidencji różnic w oknie i na stronie"
    )


def _wymien_reczne(pokazane: tuple[RecznyNkup, ...], reszta: tuple[RecznyNkup, ...]) -> str:
    return "; ".join(_opis_recznego(r) for r in pokazane) + _reszta_reczne(reszta)


def _ostrzezenie_recznych_nkupow(conn: sqlite3.Connection, okres_id: int) -> str | None:
    """Ostrzeżenie po odpisie z nkup z limitu: ręczne nkup bez dekretu w tym okresie, a `None`, gdy ich nie ma."""
    # Import w ciele funkcji: `uslugi.cit` ciągnie `zdarzenia_podmiotu`, a ten łańcuch wraca do tego modułu.
    from eliczydlo.uslugi import cit as uslugi_cit

    reczne = uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_id)
    if not reczne:
        return None
    pokazane, reszta = _pokazane_reczne(reczne)
    poczatek = (
        "W tym okresie jest ręczny koszt niepodatkowy bez numeru dekretu"
        if len(reczne) == 1
        else "W tym okresie są ręczne koszty niepodatkowe bez numeru dekretu"
    )
    return (
        f"{poczatek}: {_wymien_reczne(pokazane, reszta)}. "
        f"Jeżeli to ta sama nadwyżka ponad limit samochodu, {_usun_polecenie(pokazane)}; "
        "w oknie i na stronie to samo w ewidencji różnic. "
        f"{_DROGA_INNEGO_KOSZTU}"
    )


def _zdanie_recznych_w_naprawie(reczne: tuple[RecznyNkup, ...], *, po_naprawie_zero: bool) -> str:
    """Ręczne nkup w okresie odpisów do naprawy. Program ich nie usuwa: zdanie mówi, co sprawdzić przed
    zatwierdzeniem. Gdy po naprawie nadwyżki nie ma, wiersz z tą nadwyżką zostaje do usunięcia."""
    pokazane, reszta = _pokazane_reczne(reczne)
    lista = _wymien_reczne(pokazane, reszta)
    if len(reczne) == 1:
        poczatek = f"W okresie naprawianych odpisów jest ręczny koszt bez numeru dekretu: {lista}."
    else:
        poczatek = f"W okresie naprawianych odpisów są ręczne koszty bez numeru dekretu: {lista}."
    if po_naprawie_zero:
        return (
            f"{poczatek} Po naprawie nadwyżki nie ma, więc ręczny wiersz z tą nadwyżką trzeba usunąć. "
            f"Jeżeli to ta sama nadwyżka, {_usun_polecenie(pokazane)} i pokaż podgląd jeszcze raz."
        )
    return (
        f"{poczatek} Program ich nie usuwa: sprawdź przed zatwierdzeniem, czy to ta sama nadwyżka ponad limit samochodu. "
        f"Jeżeli tak, {_usun_polecenie(pokazane)} i pokaż podgląd jeszcze raz. Jeżeli to inny koszt, nic nie zmieniaj."
    )


def _reczne_w_planie(
    conn: sqlite3.Connection, naprawy: tuple[_OdpisPonadLimit, ...], decyzje: tuple[_OdpisPonadLimit, ...]
) -> tuple[RecznyNkup, ...]:
    """Ręczne nkup okresów z odpisami do naprawy i z decyzją człowieka, bez powtórek, od najnowszego. Plan i zdania
    liczą je tą funkcją, więc kod podglądu zmienia się razem z nimi."""
    # Import w ciele funkcji, jak w `_ostrzezenie_recznych_nkupow`.
    from eliczydlo.uslugi import cit as uslugi_cit

    okresy = dict.fromkeys(o.okres_id for o in (*naprawy, *decyzje))
    wiersze = {
        r.roznica_id: r for okres_id in okresy for r in uslugi_cit.reczne_nkupy_bez_dekretu(conn, okres_id=okres_id)
    }
    return tuple(sorted(wiersze.values(), key=lambda r: (r.data_ujecia, r.roznica_id), reverse=True))


def _rozdziel_reczne(
    reczne: tuple[RecznyNkup, ...], naprawy: tuple[_OdpisPonadLimit, ...], decyzje: tuple[_OdpisPonadLimit, ...]
) -> tuple[tuple[RecznyNkup, ...], tuple[RecznyNkup, ...]]:
    """Ręczne nkup przy okresach odpisów do naprawy oraz ręczne nkup tylko przy okresach z decyzją człowieka."""
    okresy_naprawy = {o.okres_id for o in naprawy}
    okresy_decyzji = {o.okres_id for o in decyzje} - okresy_naprawy
    return (
        tuple(r for r in reczne if r.okres_id in okresy_naprawy),
        tuple(r for r in reczne if r.okres_id in okresy_decyzji),
    )


def _zdanie_recznych_w_decyzji(reczne: tuple[RecznyNkup, ...]) -> str:
    """Ręczne nkup w okresie z odpisem czekającym na decyzję człowieka. Program ich nie rusza, a zdanie nie mówi o naprawie."""
    pokazane, reszta = _pokazane_reczne(reczne)
    lista = _wymien_reczne(pokazane, reszta)
    if len(reczne) == 1:
        poczatek = f"W okresie z decyzją człowieka jest ręczny koszt bez numeru dekretu: {lista}."
    else:
        poczatek = f"W okresie z decyzją człowieka są ręczne koszty bez numeru dekretu: {lista}."
    return (
        f"{poczatek} Program ich nie rusza. Jeżeli to ta sama nadwyżka ponad limit samochodu, "
        f"{_usun_polecenie(pokazane)}. Jeżeli to inny koszt, nic nie zmieniaj."
    )


def _razem_nkup(naprawy: tuple[_OdpisPonadLimit, ...]) -> Decimal:
    return sum((o.nkup for o in naprawy), Decimal("0"))


@dataclass(frozen=True)
class _NadwyzkaOdpisu:
    """Rachunek limitu jednego odpisu: rata podatkowa, jej koszt po limicie i nadwyżka, która nią nie jest (nkup)."""

    odpis_podatkowy: Decimal
    koszt: Decimal
    nkup: Decimal


def _nadwyzka_odpisu(
    conn: sqlite3.Connection,
    *,
    srodek_trwaly_id: int,
    miesiac: str,
    wartosc_samochodu: Decimal,
    klucz: str,
    dzien: date,
) -> _NadwyzkaOdpisu:
    """Jedyny rachunek nkup z limitu odpisu: zaksięgowanie odpisu i lista odpisów do dopisania po zmianie napędu
    liczą go tą funkcją, więc nie mogą się rozjechać. Rata podatkowa z planu, koszt z `koszt_samochodu`."""
    plan = ksiegi_amortyzacja.plan_amortyzacji(conn, srodek_trwaly_id)
    rata = next((r for r in plan if r.miesiac == miesiac), None)
    if rata is None:
        raise KsiegiError(
            f"Brak raty podatkowej składnika {srodek_trwaly_id} za {miesiac}.",
            kod="ksiegi.odpis_poza_planem",
        )
    koszt = kpir_srodki_trwale.koszt_samochodu(rata.kwota_podatkowa, wartosc_samochodu, klucz, dzien)
    return _NadwyzkaOdpisu(rata.kwota_podatkowa, koszt, rata.kwota_podatkowa - koszt)


@dataclass(frozen=True)
class _OdpisPonadLimit:
    """Odpis, którego nkup z limitu trzeba dopisać albo poprawić. `nkup` to nadwyżka po podanym napędzie. `wpisane` to
    nkup z limitu już zapisany na dekrecie tego odpisu, a `inne` nkup z innym tytułem na tym samym dekrecie, jako
    (id różnicy, kwota). Dekret odpisu przyjmuje jeden nkup, więc każdy wpis z `wpisane` albo `inne` trzeba usunąć."""

    miesiac: str
    dekret_id: int
    okres_id: int
    okres_nazwa: str
    okres_do: date
    #: Złożony CIT-8 za rok początku okresu: tylko on zamyka odpis dla programu, pieczęć okresu nie.
    cit8_zlozony: bool
    dzien: date
    nkup: Decimal
    wpisane: tuple[tuple[int, Decimal], ...] = ()
    inne: tuple[tuple[int, Decimal], ...] = ()

    @property
    def wszystkie(self) -> tuple[tuple[int, Decimal], ...]:
        return self.wpisane + self.inne


@dataclass(frozen=True)
class _PrzegladOdpisow:
    """Odpisy z różnicą do naprawy: te z nadwyżką ponad limit (także z innym tytułem na dekrecie) oraz miesiące, za które
    reguły limitu w programie nie ma."""

    ponad_limit: tuple[_OdpisPonadLimit, ...]
    bez_reguly: tuple[str, ...]


def _symbol_745(kst: str) -> bool:
    return kpir_kst.symbol_wykazu(kst).startswith(kpir_kst.SYMBOL_SAMOCHOD_ELEKTRYCZNY)


def _ma_odpisy(conn: sqlite3.Connection, srodek_trwaly_id: int) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ? LIMIT 1", (srodek_trwaly_id,)
        ).fetchone()
        is not None
    )


def naped_samochodu_do_wpisu(conn: sqlite3.Connection, srodek_trwaly_id: int) -> bool:
    """Czy składnik przyjmuje napęd i emisję CO2 samochodu osobowego. Jedna reguła dla usługi (odmowa), strony
    (formularz) i okna: KŚT 741 zawsze; KŚT 745 z odpowiedzią „osobowy” albo bez odpowiedzi; KŚT 745 z „nieosobowy”
    tylko bez odpisów, bo zmiana odpowiedzi po odpisie zmieniłaby koszt odpisów już w księgach. Pozostałe KŚT: nie."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute("SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)).fetchone()
    if wiersz is None:
        return False
    odpowiedz = kpir_kst.odpowiedz_samochod_osobowy(wiersz["kst"], wiersz["kategoria_samochodu"], wiersz["samochod_osobowy"])
    if odpowiedz is not False:
        return True
    return _symbol_745(wiersz["kst"]) and not _ma_odpisy(conn, srodek_trwaly_id)


_PRZYPIS_NAPEDU = (
    "Limit odpisu z art. 16 ust. 1 pkt 4 ustawy o CIT zależy od napędu i emisji silnika spalinowego. "
    "Bez tych danych odpis od samochodu nie zostanie zaksięgowany."
)
_PRZYPIS_NIEOSOBOWY = (
    "Odpowiedź „nieosobowy” znaczy, że odpisy od tego samochodu idą bez limitu. Ten formularz wypełnia się tylko, "
    "gdy samochód jest jednak osobowy: zapis napędu zmienia odpowiedź na osobową i takiej zmiany nie da się cofnąć, "
    "bo program nie wraca do „nieosobowy”, gdy składnik ma już napęd."
)


def przypis_formularza_napedu(conn: sqlite3.Connection, srodek_trwaly_id: int) -> str | None:
    """Zdanie nad formularzem napędu na karcie składnika, `None`, gdy formularza nie ma. Ta sama reguła co
    `naped_samochodu_do_wpisu`, więc strona nic nie liczy. Dla KŚT 745 z „nieosobowy” (bez odpisów) można zapisać tylko
    samochód osobowy, a zapis jest nieodwracalny, bo odpisy takiego samochodu idą bez limitu."""
    if not naped_samochodu_do_wpisu(conn, srodek_trwaly_id):
        return None
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT kst, kategoria_samochodu, samochod_osobowy FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    odpowiedz = kpir_kst.odpowiedz_samochod_osobowy(
        wiersz["kst"], wiersz["kategoria_samochodu"], wiersz["samochod_osobowy"]
    )
    return _PRZYPIS_NIEOSOBOWY if odpowiedz is False else _PRZYPIS_NAPEDU


def _przeglad_odpisow(
    conn: sqlite3.Connection, *, srodek_trwaly_id: int, naped: str, emisja_co2: int | None
) -> _PrzegladOdpisow:
    """Odpisy z różnicą między nadwyżką ponad limit a nkup z limitu już zapisanym na dekrecie. Liczy je zapis napędu
    i podgląd naprawy, więc obie drogi dają ten sam wynik.

    Liczy tymi samymi funkcjami co zaksięgowanie odpisu, z napędu i emisji podanych przez wołającego (przy zapisie
    napędu jeszcze ich nie ma w bazie; plan i daty nie zależą od napędu). Porównuje nadwyżkę z sumą nkup z limitu już zapisanych na dekrecie
    odpisu: miesiąc, w którym obie są równe, pomija się, a inną sumę (także zerową przy innym napędzie) wymienia z
    wpisami do poprawienia. Wpis z innym tytułem na tym dekrecie nie pozwala pominąć miesiąca, bo trzeba go sprawdzić. Miesiąc bez reguły nie dostaje kwoty ani polecenia: program nie ma limitu za ten dzień, a gdy na dekrecie już jest wpis z limitem, miesiąc nie idzie też na listę bez reguły.
    Miesiąc w kartotece CIT w ryczałcie też pomija się: nkup nie zmienia tam podatku. Wiersz odpisu na dekrecie stornowanym albo na stornie się pomija: po stornie odpisu nie ma go w księgach, a wiersz zostawiony przez starsze storno zablokowałby całą naprawę, bo zatwierdzenie odmawia transakcji z takim dekretem. Odpisy bez dekretu (KPiR) nie
    mają czego wiązać z nkup, więc tu ich nie ma."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT wartosc_poczatkowa, data_przyjecia FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    wartosc = Decimal(str(wiersz["wartosc_poczatkowa"]))
    klucz = podatki_cit.klucz_limitu_samochodu(naped, emisja_co2, date.fromisoformat(wiersz["data_przyjecia"]))
    odpisy = conn.execute(
        "SELECT o.miesiac, o.dekret_id FROM odpis_amortyzacyjny AS o "
        "JOIN dekret AS d ON d.id = o.dekret_id "
        "WHERE o.srodek_trwaly_id = ? AND o.dekret_id IS NOT NULL "
        "AND d.status <> 'stornowany' AND d.storno_do_dekretu_id IS NULL ORDER BY o.miesiac",
        (srodek_trwaly_id,),
    ).fetchall()
    ponad: list[_OdpisPonadLimit] = []
    bez_reguly: list[str] = []
    for miesiac, dekret_id in odpisy:
        dzien = _ostatni_dzien_miesiaca(miesiac)
        karta = podatki_cit.profil_lub_brak(conn, dzien)
        if karta is not None and karta.status_podatnika == "ryczalt":
            continue
        # Nkup z limitu (ta sama podstawa, którą wpisuje odpis i polecenie) liczy się do sumy. Wpis z inną podstawą
        # na tym dekrecie nie jest nkup z limitu, ale dekret odpisu przyjmuje jeden nkup, więc trzeba go usunąć.
        wpisane_lista: list[tuple[int, Decimal]] = []
        inne_lista: list[tuple[int, Decimal]] = []
        for id_roznicy, kwota_grosze, podstawa in conn.execute(
            "SELECT id, kwota_grosze, podstawa_prawna FROM roznica_podatkowa "
            "WHERE dekret_id = ? AND rodzaj = 'nkup' ORDER BY id",
            (dekret_id,),
        ).fetchall():
            wpis = (int(id_roznicy), Decimal(int(kwota_grosze)) / 100)
            (wpisane_lista if podstawa == PODSTAWA_NKUP_LIMIT_ODPISU else inne_lista).append(wpis)
        wpisane = tuple(wpisane_lista)
        inne = tuple(inne_lista)
        if not rejestr_regul.obowiazuje_klucz(klucz, dzien):
            # Wpis z limitem na dekrecie zostaje bez komunikatu: limit nie ma reguły, którą program mógłby sprawdzić.
            # Sam wpis z innym tytułem nie jest limitem, więc miesiąc trafia na listę.
            if not wpisane:
                bez_reguly.append(miesiac)
            continue
        nadwyzka = _nadwyzka_odpisu(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            miesiac=miesiac,
            wartosc_samochodu=wartosc,
            klucz=klucz,
            dzien=dzien,
        )
        if not inne and sum((kwota for _, kwota in wpisane), Decimal("0")) == nadwyzka.nkup:
            continue
        okres = ksiegi_model.okres_dla_daty(conn, dzien)
        if okres is None:
            raise KsiegiError(
                f"Dzień {dzien.isoformat()} nie należy do żadnego okresu obrotowego, więc nkup odpisu {miesiac} nie ma gdzie wejść.",
                kod="ksiegi.okres_nieznany",
            )
        ponad.append(
            _OdpisPonadLimit(
                miesiac=miesiac,
                dekret_id=int(dekret_id),
                okres_id=okres.id,
                okres_nazwa=okres.nazwa,
                okres_do=okres.data_do,
                cit8_zlozony=_cit8_zlozony(conn, okres),
                dzien=dzien,
                nkup=nadwyzka.nkup,
                wpisane=wpisane,
                inne=inne,
            )
        )
    return _PrzegladOdpisow(ponad_limit=tuple(ponad), bez_reguly=tuple(bez_reguly))


def _opis_nkupu_odpisu(o: _OdpisPonadLimit, srodek_trwaly_id: int) -> str:
    """Opis nkup z limitu na dekrecie odpisu: ten sam tekst w poleceniu ręcznym i w zapisie naprawy."""
    return f"Odpis {o.miesiac} powyżej limitu samochodu osobowego (składnik {srodek_trwaly_id})"


def _argumenty_nkupu_odpisu(o: _OdpisPonadLimit, srodek_trwaly_id: int, kwota: Decimal) -> str:
    """Argumenty `cit roznica dodaj` z numerem dekretu odpisu, bez backticków: ten sam zapis w zdaniu i w poleceniu."""
    return (
        f"cit roznica dodaj --okres {o.okres_id} --data {o.dzien.isoformat()} --rodzaj nkup "
        f"--kwota {formatuj_kwote(kwota)} --dekret {o.dekret_id} "
        f'--opis "{_opis_nkupu_odpisu(o, srodek_trwaly_id)}" '
        f'--podstawa-prawna "{PODSTAWA_NKUP_LIMIT_ODPISU}"'
    )


def _polecenie_nkupu_odpisu(o: _OdpisPonadLimit, srodek_trwaly_id: int, kwota: Decimal) -> str:
    """Polecenie `cit roznica dodaj` z numerem dekretu odpisu: storno odpisu zdejmuje wtedy ten nkup, a ponowne liczenie
    nie zgłosi miesiąca, który już go ma."""
    return f"`{_argumenty_nkupu_odpisu(o, srodek_trwaly_id, kwota)}`."


def _wiersz(ids: list[int]) -> str:
    """Numer wiersza ewidencji różnic: ten sam, który okno pokazuje w kolumnie „Nr” i który polecenie przyjmuje jako `--id`."""
    return ("wiersz nr " if len(ids) == 1 else "wiersze nr ") + ", ".join(str(i) for i in ids)


def _usun_polecenia(ids: list[int]) -> str:
    return ", ".join(f"`cit roznica usun --id {i}`" for i in ids)


def _ile(roznica: Decimal) -> str:
    """Różnica między należną kwotą a sumą w ewidencji, słowami: brakuje, za dużo albo zgadza się."""
    if roznica > 0:
        return f"brakuje {formatuj_kwote(roznica)} zł"
    if roznica < 0:
        return f"jest o {formatuj_kwote(-roznica)} zł za dużo"
    return "zgadza się"


def _opis_dekretu(o: _OdpisPonadLimit) -> str:
    """Co stoi na dekrecie odpisu, osobno z limitu i z innego tytułu, z numerami wierszy."""
    z_limitu = sum((kwota for _, kwota in o.wpisane), Decimal("0"))
    z_innego = sum((kwota for _, kwota in o.inne), Decimal("0"))
    limit = f"z limitu {formatuj_kwote(z_limitu)} zł"
    if o.wpisane:
        limit += f" ({_wiersz([i for i, _ in o.wpisane])})"
    inny = f"z innego tytułu {formatuj_kwote(z_innego)} zł"
    if o.inne:
        inny += f" ({_wiersz([i for i, _ in o.inne])})"
    return f"{limit}, {inny}"


def _zdanie_otwarty_z_innym_tytulem(srodek_trwaly_id: int, o: _OdpisPonadLimit) -> str:
    """Odpis w okresie otwartym, na dekrecie którego jest nkup z innym tytułem. Dekret odpisu przyjmuje jeden nkup, więc
    każda droga zaczyna się od usunięcia wierszy z dekretem; limit wpisuje się potem raz, z numerem dekretu."""
    z_limitu = sum((kwota for _, kwota in o.wpisane), Decimal("0"))
    z_innego = sum((kwota for _, kwota in o.inne), Decimal("0"))
    ids_inne = [i for i, _ in o.inne]
    ids_wszystkie = [i for i, _ in o.wszystkie]
    wstep = (
        f"Za {o.miesiac} na dekrecie odpisu są: {_opis_dekretu(o)}. "
        f"Według napędu z limitu powinno być {formatuj_kwote(o.nkup)} zł. Sprawdź {_wiersz(ids_inne)}."
    )
    if z_limitu == o.nkup:
        return (
            f"{wstep} Jeżeli to ten sam limit zapisany innymi słowami, usuń je poleceniami {_usun_polecenia(ids_inne)}. "
            "Jeżeli to inny koszt, nic nie zmieniaj."
        )
    polecenie = _polecenie_nkupu_odpisu(o, srodek_trwaly_id, o.nkup)
    if z_limitu == 0 and z_innego == o.nkup:
        ten_sam = f"Jeżeli to ten sam limit zapisany innymi słowami w kwocie {formatuj_kwote(o.nkup)} zł, nic nie zmieniaj."
    else:
        ten_sam = f"Jeżeli to ten sam limit zapisany innymi słowami, usuń je poleceniami {_usun_polecenia(ids_wszystkie)}"
        ten_sam += f", potem dopisz {formatuj_kwote(o.nkup)} zł z limitu: {polecenie}." if o.nkup else "."
    if o.nkup:
        inny_koszt = (
            f"Jeżeli to inny koszt, usuń je poleceniami {_usun_polecenia(ids_wszystkie)}, "
            f"wpisz inny koszt {formatuj_kwote(z_innego)} zł ponownie bez numeru dekretu, "
            f"{TEKST_POTWIERDZENIA_INNEGO_KOSZTU}, potem dopisz {formatuj_kwote(o.nkup)} zł z limitu: {polecenie}."
        )
    else:
        ids_z_limitem = [i for i, _ in o.wpisane]
        inny_koszt = (
            f"Jeżeli to inny koszt, zostaw go, a {_wiersz(ids_z_limitem)} z limitu usuń: {_usun_polecenia(ids_z_limitem)}."
        )
    return f"{wstep} {ten_sam} {inny_koszt}"


def _cit8_zlozony(conn: sqlite3.Connection, okres: OkresObrotowy) -> bool:
    """Czy za rok początku okresu złożono CIT-8. Tylko to zamyka ewidencję różnic, a pieczęć okresu nie."""
    return zlozenia_model.zlozono_warunkiem(conn, zlozenia_model.WARUNEK_CIT8, str(okres.data_od.year))


def _zdanie_cit8_z_innym_tytulem(o: _OdpisPonadLimit) -> str:
    """Odpis za rok ze złożonym CIT-8, na dekrecie którego jest nkup z innym tytułem. Program nic tu nie zmienia, więc
    podaje, ile brakuje albo ile za dużo, osobno dla obu odczytań wpisu: ten sam limit albo inny koszt."""
    z_limitu = sum((kwota for _, kwota in o.wpisane), Decimal("0"))
    z_innego = sum((kwota for _, kwota in o.inne), Decimal("0"))
    suma = z_limitu + z_innego
    wstep = (
        f"Za {o.miesiac} złożono CIT-8 za okres obrotowy „{o.okres_nazwa}”, więc program nie zmienia wpisów na tym dekrecie. "
        f"Według napędu z limitu powinno być {formatuj_kwote(o.nkup)} zł. Na dekrecie odpisu są: {_opis_dekretu(o)}. "
        f"Sprawdź {_wiersz([i for i, _ in o.inne])}. "
    )
    ten_sam = (
        f"Jeżeli to ten sam limit zapisany innymi słowami, z limitu jest {formatuj_kwote(suma)} zł: "
        f"{_ile(o.nkup - suma)}. "
    )
    inny_koszt = f"Jeżeli to inny koszt, z limitu jest {formatuj_kwote(z_limitu)} zł: {_ile(o.nkup - z_limitu)}."
    zamkniecie = ""
    if o.nkup != suma or o.nkup != z_limitu:
        zamkniecie = " Różnicę poprawia się poza programem: złóż korektę CIT-8 za ten rok."
    return f"{wstep}{ten_sam}{inny_koszt}{zamkniecie}"


def _podzial_odpisow(
    przeglad: _PrzegladOdpisow,
) -> tuple[tuple[_OdpisPonadLimit, ...], tuple[_OdpisPonadLimit, ...], tuple[_OdpisPonadLimit, ...]]:
    """Odpisy z różnicą na trzy grupy: do naprawy programem (okres otwarty, na dekrecie tylko nkup z limitu), do decyzji
    człowieka (okres otwarty, na dekrecie inny tytuł) i poza programem (okres zamknięty)."""
    naprawy = tuple(o for o in przeglad.ponad_limit if not o.cit8_zlozony and not o.inne)
    decyzje = tuple(o for o in przeglad.ponad_limit if not o.cit8_zlozony and o.inne)
    zlozony_cit8 = tuple(o for o in przeglad.ponad_limit if o.cit8_zlozony)
    return naprawy, decyzje, zlozony_cit8


def _reczna_droga_naprawy(o: _OdpisPonadLimit, srodek_trwaly_id: int) -> str:
    """Jeden miesiąc drogą ręczną: wiersze z limitu do usunięcia (numery, okno i strona oraz polecenia), potem nkup
    z numerem dekretu i kwotą. Bez backticków, bo zdanie niesie tylko jedno polecenie do skopiowania."""
    kroki: list[str] = []
    if o.wpisane:
        ids = [i for i, _ in o.wpisane]
        usun = "; ".join(f"cit roznica usun --id {i}" for i in ids)
        wiersze = ", ".join(f"{i} ({formatuj_kwote(kwota)} zł)" for i, kwota in o.wpisane)
        prefiks = "wiersz nr " if len(ids) == 1 else "wiersze nr "
        kroki.append(f"W oknie i na stronie: usuń {prefiks}{wiersze} z ewidencji różnic ({usun})")
    if o.nkup > 0:
        kroki.append(
            f"dopisz nkup {formatuj_kwote(o.nkup)} zł na dekret nr {o.dekret_id} "
            f"({_argumenty_nkupu_odpisu(o, srodek_trwaly_id, o.nkup)})"
        )
    return f"{o.miesiac}: " + ", potem ".join(kroki) + "."


def _zdanie_naprawy(srodek_trwaly_id: int, naprawy: tuple[_OdpisPonadLimit, ...]) -> str:
    """Miesiące z nkup do naprawy: kwoty, suma, polecenie naprawy jednym zatwierdzeniem, droga w oknie i na stronie
    oraz droga ręczna z numerami wierszy, dekretami i kwotami. Zdanie nic nie zapisuje."""
    miesiace = ", ".join(f"{o.miesiac} ({formatuj_kwote(o.nkup)} zł)" for o in naprawy)
    razem = _razem_nkup(naprawy)
    reczna = "; ".join(_reczna_droga_naprawy(o, srodek_trwaly_id) for o in naprawy)
    if razem == 0:
        wstep = (
            f"Odpisy za {miesiace}: według napędu nadwyżki ponad limit samochodu osobowego nie ma, "
            "a ewidencja jeszcze ją pokazuje."
        )
    else:
        wstep = (
            f"Odpisy za {miesiace}: według napędu nadwyżka ponad limit samochodu osobowego ma wynieść łącznie "
            f"{formatuj_kwote(razem)} zł, a ewidencja jeszcze tego nie pokazuje."
        )
    return (
        f"{wstep} Naprawa jednym zatwierdzeniem: "
        f"podgląd `ksiegi amortyzacja limit-samochodu --srodek {srodek_trwaly_id}`, potem to samo z opcją "
        "--zatwierdz KOD, kodem z podglądu. W oknie i na stronie ta sama naprawa to przycisk „Napraw limit "
        "samochodu…” na karcie składnika. Ręcznie, miesiąc po miesiącu: "
        f"{reczna}"
    )


def _wskazowka_cit8(odpisy: tuple[_OdpisPonadLimit, ...]) -> str | None:
    """Okres obrotowy, którego koniec już minął, dostaje wskazówkę o korekcie CIT-8."""
    skonczone = [o for o in odpisy if o.okres_do < _dzis()]
    if not skonczone:
        return None
    okresy = list(dict.fromkeys(f"„{o.okres_nazwa}” (do {o.okres_do:%d.%m.%Y})" for o in skonczone))
    if len(okresy) == 1:
        return f"Okres obrotowy {okresy[0]} już się skończył: jeżeli CIT-8 za ten rok jest już złożony, złóż jego korektę."
    return (
        f"Okresy obrotowe {', '.join(okresy)} już się skończyły: jeżeli CIT-8 za te lata jest już złożony, złóż ich korekty."
    )


def _zdanie_zlozony_cit8_poza(
    zlozony_cit8: tuple[_OdpisPonadLimit, ...], bez_reguly: tuple[str, ...]
) -> list[str]:
    """Co program zostawia poza ewidencją: odpisy za rok ze złożonym CIT-8 (ewidencji się w nim nie zmienia) i miesiąc bez reguły limitu."""
    czesci: list[str] = []
    nowe = [o for o in zlozony_cit8 if not o.wszystkie]
    if nowe:
        miesiace = ", ".join(f"{o.miesiac} ({formatuj_kwote(o.nkup)} zł)" for o in nowe)
        razem = sum((o.nkup for o in nowe), Decimal("0"))
        czesci.append(
            f"Odpisy za {miesiace} weszły do kosztów ponad limit samochodu osobowego, łącznie {formatuj_kwote(razem)} zł. "
            "Za ich rok złożono CIT-8, więc ewidencji różnic w tym okresie już się nie zmienia i program tej "
            "różnicy nie dopisze. Złóż korektę CIT-8 za ten rok poza programem."
        )
    for o in zlozony_cit8:
        if not o.wszystkie:
            continue
        if o.inne:
            czesci.append(_zdanie_cit8_z_innym_tytulem(o))
            continue
        z_limitu = sum((kwota for _, kwota in o.wpisane), Decimal("0"))
        czesci.append(
            f"Za {o.miesiac} złożono CIT-8 za okres obrotowy „{o.okres_nazwa}”, więc program nie zmienia wpisów na tym dekrecie. "
            f"Według napędu z limitu powinno być {formatuj_kwote(o.nkup)} zł, a w ewidencji z limitu jest "
            f"{formatuj_kwote(z_limitu)} zł: {_ile(o.nkup - z_limitu)}. "
            "Różnicę poprawia się poza programem: złóż korektę CIT-8 za ten rok."
        )
    if bez_reguly:
        czesci.append(
            f"Za {', '.join(bez_reguly)} program nie ma limitu samochodu osobowego (reguły limitu w programie zaczynają się "
            "od 1.01.2026). Jeżeli wartość samochodu przekracza limit z tamtego okresu, nadwyżkę ponad limit trzeba policzyć "
            "poza programem; gdy CIT-8 za ten rok jest złożony, złóż jego korektę."
        )
    return czesci


def _zdanie_odpisow(conn: sqlite3.Connection, srodek_trwaly_id: int, przeglad: _PrzegladOdpisow) -> str | None:
    """Gotowe zdanie dla CLI, okna i strony po zapisie napędu. Miesiące do naprawy programem dostają kwoty, sumę i jedno
    polecenie `ksiegi amortyzacja limit-samochodu`. Okres otwarty z innym tytułem na dekrecie zostaje decyzją człowieka,
    okres zamknięty i miesiąc bez reguły limitu leżą poza programem; każde ma swoje zdanie. Gdy koniec okresu już minął,
    dochodzi wskazówka o korekcie CIT-8. `None`, gdy nie ma czego wymieniać."""
    naprawy, decyzje, zlozony_cit8 = _podzial_odpisow(przeglad)
    czesci: list[str] = []
    if naprawy:
        czesci.append(_zdanie_naprawy(srodek_trwaly_id, naprawy))
    przy_naprawie, przy_decyzji = _rozdziel_reczne(_reczne_w_planie(conn, naprawy, decyzje), naprawy, decyzje)
    if przy_naprawie:
        czesci.append(_zdanie_recznych_w_naprawie(przy_naprawie, po_naprawie_zero=_razem_nkup(naprawy) == 0))
    czesci.extend(_zdanie_otwarty_z_innym_tytulem(srodek_trwaly_id, o) for o in decyzje)
    if przy_decyzji:
        czesci.append(_zdanie_recznych_w_decyzji(przy_decyzji))
    cit8 = _wskazowka_cit8(naprawy + decyzje)
    if cit8 is not None:
        czesci.append(cit8)
    czesci.extend(_zdanie_zlozony_cit8_poza(zlozony_cit8, przeglad.bez_reguly))
    return " ".join(czesci) or None


def ustaw_dane_samochodu(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    srodek_trwaly_id: int,
    emisja_co2: int | None,
    naped: str,
) -> str | None:
    """Rodzaj napędu i emisja CO2 samochodu osobowego, potrzebne do limitu odpisu CIT.

    Odmawia, gdy składnik nie jest samochodem osobowym, gdy napęd spoza listy, gdy emisja
    jest przy napędzie elektrycznym albo wodorowym (nie ma wtedy wpływu na limit), gdy
    emisja jest ujemna, i gdy spalinowy nie ma emisji.

    Odpisy zaksięgowane bez limitu (sprzed wpisania napędu) dostają nadwyżkę dopiero przy zatwierdzeniu
    `ksiegi amortyzacja limit-samochodu`. Usługa liczy je tymi funkcjami co odpis i zwraca zdanie wskazujące tę drogę
    albo `None`, gdy nie ma czego wymieniać."""
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma składnika majątku o identyfikatorze {srodek_trwaly_id}.",
            kod="ksiegi.skladnik_nieznany",
        )
    if not naped_samochodu_do_wpisu(conn, srodek_trwaly_id):
        zdanie_odmowy = (
            f"Napęd dotyczy samochodu osobowego (KŚT 741 albo 745 z odpowiedzią osobowy). "
            f"Składnik {srodek_trwaly_id} nim nie jest."
        )
        if not _symbol_745(wiersz["kst"]):
            raise NieprawidloweDaneError(zdanie_odmowy, kod="ksiegi.nie_samochod")
        # KŚT 745 z „nieosobowy” przy odpisach: zmiana na osobowy zmieniłaby koszt odpisów już w księgach, a nie ma tu
        # storna, więc odpowiedź zostaje.
        raise NieprawidloweDaneError(
            zdanie_odmowy + " Składnik ma zaksięgowane odpisy, więc odpowiedzi „nieosobowy” nie zmienia się "
            "przy wpisie napędu; odpisy zdejmuje się stornem.",
            kod="ksiegi.nieosobowy_z_odpisami",
        )
    if naped not in podatki_cit.NAPEDY_SAMOCHODU:
        raise NieprawidloweDaneError(
            f"Rodzaj napędu „{naped}” nie istnieje. Dozwolone: "
            + ", ".join(podatki_cit.NAPEDY_SAMOCHODU) + ".",
            kod="ksiegi.naped_samochodu",
        )
    if emisja_co2 is not None and emisja_co2 < 0:
        raise NieprawidloweDaneError(
            f"Emisja CO2 nie może być ujemna ({emisja_co2} g/km).", kod="ksiegi.emisja_co2"
        )
    if naped != "spalinowy" and emisja_co2 is not None:
        raise NieprawidloweDaneError(
            f"Emisja CO2 dotyczy wyłącznie silnika spalinowego, a napęd to „{naped}”. "
            "Bez emisji limit i tak wynika z napędu, więc wpis byłby zbędną daną.",
            kod="ksiegi.emisja_co2",
        )
    # Spalinowy bez emisji odmawia w samej regule limitu; wołamy ją tu, żeby odmowa padła
    # przy wpisie danych, a nie dopiero przy odpisie. Klucz zależy też od daty przyjęcia, ale
    # ta odmowa dotyczy tylko napędu i emisji, więc sprawdza samą kategorię.
    podatki_cit.kategoria_limitu_samochodu(naped, emisja_co2)
    with operacja(conn, kontekst):
        przeglad = _przeglad_odpisow(conn, srodek_trwaly_id=srodek_trwaly_id, naped=naped, emisja_co2=emisja_co2)
        dane_odpisow: list[dict[str, str | int]] = [
            {"miesiac": o.miesiac, "dekret_id": o.dekret_id, "kwota": str(o.nkup)} for o in przeglad.ponad_limit
        ]
        ksiegi_amortyzacja.ustaw_dane_samochodu(
            conn,
            srodek_trwaly_id=srodek_trwaly_id,
            emisja_co2=emisja_co2,
            naped=naped,
            odpisy_ponad_limit=dane_odpisow,
            miesiace_bez_reguly=list(przeglad.bez_reguly),
        )
    return _zdanie_odpisow(conn, srodek_trwaly_id, przeglad)


@dataclass(frozen=True)
class PlanNaprawyLimitu:
    """Podgląd naprawy nkup z limitu odpisów samochodu. `naprawy` zatwierdza się jednym poleceniem, `decyzje` i `zlozony_cit8`
    program zostawia i wymienia z powodem. `kod` to skrót planu; zatwierdzenie odmawia, gdy stan się zmienił."""

    srodek_trwaly_id: int
    naprawy: tuple[_OdpisPonadLimit, ...]
    decyzje: tuple[_OdpisPonadLimit, ...]
    zlozony_cit8: tuple[_OdpisPonadLimit, ...]
    bez_reguly: tuple[str, ...]
    reczne: tuple[RecznyNkup, ...]
    kod: str
    dane: dict[str, Any]
    tekst: str


@dataclass(frozen=True)
class WynikNaprawyLimitu:
    """Co zapisało zatwierdzenie: id wierszy z limitem, które zdjęto, i nkup dopisane (id wiersza, miesiąc, kwota)."""

    srodek_trwaly_id: int
    kod: str
    usuniete: tuple[int, ...]
    dopisane: tuple[tuple[int, str, Decimal], ...]
    tekst: str


def _krok_naprawy(o: _OdpisPonadLimit) -> str:
    """Jeden miesiąc planu: co jest na dekrecie teraz, co będzie po naprawie i kroki w tej kolejności."""
    ids = [id_roznicy for id_roznicy, _ in o.wpisane]
    kroki: list[str] = []
    teraz = "brak nkup na dekrecie"
    if o.wpisane:
        z_limitu = sum((kwota for _, kwota in o.wpisane), Decimal("0"))
        teraz = f"z limitu {formatuj_kwote(z_limitu)} zł ({_wiersz(ids)})"
        kroki.append(f"usuń {_wiersz(ids)}")
    if o.nkup > 0:
        kroki.append(f"dopisz nkup {formatuj_kwote(o.nkup)} zł z numerem dekretu {o.dekret_id}")
    return (
        f"{o.miesiac}, dekret nr {o.dekret_id}: teraz {teraz}, po naprawie {formatuj_kwote(o.nkup)} zł. "
        f"Krok: {', '.join(kroki)}."
    )


def _powod_braku_naprawy(
    decyzje: tuple[_OdpisPonadLimit, ...], zlozony_cit8: tuple[_OdpisPonadLimit, ...], bez_reguly: tuple[str, ...]
) -> str:
    if decyzje or zlozony_cit8 or bez_reguly:
        return "Pozostałe pozycje wymagają decyzji człowieka albo leżą poza programem; podgląd wymienia je z powodem."
    return "Ewidencja odpisów samochodu zgadza się z napędem albo nie ma odpisów z różnicą."


def _kwota_tekst(kwota: Decimal) -> str:
    """Kwota w kanonicznym JSON planu: zawsze z dwoma miejscami po przecinku."""
    return str(kwota.quantize(Decimal("0.01")))


def _kanoniczny_odpis(o: _OdpisPonadLimit) -> dict[str, object]:
    return {
        "miesiac": o.miesiac,
        "okres_id": o.okres_id,
        "dekret_id": o.dekret_id,
        "dzien": o.dzien.isoformat(),
        "cit8_zlozony": o.cit8_zlozony,
        "nkup": _kwota_tekst(o.nkup),
        "wpisane": [[id_roznicy, _kwota_tekst(kwota)] for id_roznicy, kwota in o.wpisane],
        "inne": [[id_roznicy, _kwota_tekst(kwota)] for id_roznicy, kwota in o.inne],
    }


def _kanoniczny_reczny(r: RecznyNkup) -> dict[str, object]:
    return {"id": r.roznica_id, "data": r.data_ujecia.isoformat(), "kwota": _kwota_tekst(r.kwota)}


def _dane_planu(
    srodek_trwaly_id: int,
    naped: str,
    emisja_co2: int | None,
    naprawy: tuple[_OdpisPonadLimit, ...],
    decyzje: tuple[_OdpisPonadLimit, ...],
    zlozony_cit8: tuple[_OdpisPonadLimit, ...],
    bez_reguly: tuple[str, ...],
    reczne: tuple[RecznyNkup, ...],
) -> dict[str, object]:
    """Cały plan jako dane: dziennik zapisuje go przed zmianą, a kanoniczny JSON tych danych daje kod podglądu."""
    return {
        "srodek_trwaly_id": srodek_trwaly_id,
        "naped": naped,
        "emisja_co2": emisja_co2,
        "naprawy": [_kanoniczny_odpis(o) for o in naprawy],
        "decyzje": [_kanoniczny_odpis(o) for o in decyzje],
        "zlozony_cit8": [_kanoniczny_odpis(o) for o in zlozony_cit8],
        "bez_reguly": list(bez_reguly),
        "reczne": [_kanoniczny_reczny(r) for r in reczne],
    }


def _tekst_podgladu(
    srodek_trwaly_id: int,
    naped: str,
    emisja_co2: int | None,
    naprawy: tuple[_OdpisPonadLimit, ...],
    decyzje: tuple[_OdpisPonadLimit, ...],
    zlozony_cit8: tuple[_OdpisPonadLimit, ...],
    bez_reguly: tuple[str, ...],
    reczne: tuple[RecznyNkup, ...],
    kod: str,
) -> str:
    opis_napedu = naped if emisja_co2 is None else f"{naped}, emisja CO2 {emisja_co2} g/km"
    linie = [f"Składnik {srodek_trwaly_id}: napęd {opis_napedu}."]
    przy_naprawie, przy_decyzji = _rozdziel_reczne(reczne, naprawy, decyzje)
    if naprawy:
        razem = _razem_nkup(naprawy)
        do_usuniecia = sum(len(o.wpisane) for o in naprawy)
        miesiace = ", ".join(o.miesiac for o in naprawy)
        linie.append(
            f"Do naprawy programem, miesiące {miesiace}: nkup po naprawie razem {formatuj_kwote(razem)} zł, "
            f"wierszy z limitu do usunięcia {do_usuniecia}."
        )
        linie.extend(f"  {_krok_naprawy(o)}" for o in naprawy)
        if przy_naprawie:
            linie.append(_zdanie_recznych_w_naprawie(przy_naprawie, po_naprawie_zero=razem == 0))
        linie.append("Zatwierdzenie zapisze te kroki naraz, albo nic:")
        linie.append(f"  `ksiegi amortyzacja limit-samochodu --srodek {srodek_trwaly_id} --zatwierdz {kod}`")
    else:
        linie.append(f"Do naprawy programem nic. {_powod_braku_naprawy(decyzje, zlozony_cit8, bez_reguly)}")
    if decyzje:
        linie.append("Do decyzji człowieka, program ich nie rusza:")
        linie.extend(f"  {_zdanie_otwarty_z_innym_tytulem(srodek_trwaly_id, o)}" for o in decyzje)
        if przy_decyzji:
            linie.append(f"  {_zdanie_recznych_w_decyzji(przy_decyzji)}")
    poza = _zdanie_zlozony_cit8_poza(zlozony_cit8, bez_reguly)
    if poza:
        linie.append("Poza programem:")
        linie.extend(f"  {zdanie}" for zdanie in poza)
    cit8 = _wskazowka_cit8(naprawy + decyzje)
    if cit8 is not None:
        linie.append(cit8)
    return "\n".join(linie)


def _tekst_wyniku(
    srodek_trwaly_id: int,
    kod: str,
    usuniete: tuple[int, ...],
    dopisane: tuple[tuple[int, str, Decimal], ...],
) -> str:
    linie = [f"Naprawa nkup z limitu samochodu zapisana (składnik {srodek_trwaly_id}, kod {kod})."]
    if usuniete:
        linie.append(f"Usunięto {_wiersz(list(usuniete))}.")
    linie.extend(
        f"Dopisano nkup {formatuj_kwote(kwota)} zł za {miesiac} ({_wiersz([id_roznicy])})."
        for id_roznicy, miesiac, kwota in dopisane
    )
    return "\n".join(linie)


def _samochod_osobowy_do_naprawy(conn: sqlite3.Connection, srodek_trwaly_id: int) -> bool:
    """Czy składnik jest samochodem osobowym w rozumieniu limitu. Reguła napędu decyduje o składnikach innych niż
    samochód; odpowiedź „nieosobowy” wyłącza KŚT 745 także wtedy, gdy odpisów jeszcze nie ma."""
    if not naped_samochodu_do_wpisu(conn, srodek_trwaly_id):
        return False
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT kst, kategoria_samochodu, samochod_osobowy FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    return (
        kpir_kst.odpowiedz_samochod_osobowy(wiersz["kst"], wiersz["kategoria_samochodu"], wiersz["samochod_osobowy"])
        is not False
    )


def _plan_naprawy_limitu(conn: sqlite3.Connection, *, srodek_trwaly_id: int) -> PlanNaprawyLimitu:
    conn.row_factory = sqlite3.Row
    wiersz = conn.execute(
        "SELECT naped_samochodu, emisja_co2 FROM srodek_trwaly WHERE id = ?", (srodek_trwaly_id,)
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Nie ma składnika majątku o identyfikatorze {srodek_trwaly_id}.",
            kod="ksiegi.skladnik_nieznany",
        )
    if not _samochod_osobowy_do_naprawy(conn, srodek_trwaly_id):
        raise NieprawidloweDaneError(
            f"Składnik {srodek_trwaly_id} nie jest samochodem osobowym, więc limit odpisu go nie dotyczy i naprawy nie ma. "
            "Podgląd i zatwierdzenie dotyczą wyłącznie samochodu osobowego.",
            kod="ksiegi.nie_samochod_osobowy",
        )
    naped: str | None = wiersz["naped_samochodu"]
    if naped is None:
        raise NieprawidloweDaneError(
            f"Składnik {srodek_trwaly_id} nie ma wpisanego napędu, więc limitu odpisów nie da się policzyć. "
            f"Wpisz napęd poleceniem `ksiegi amortyzacja samochod --srodek {srodek_trwaly_id} --naped ...` albo w oknie przyciskiem „Dane samochodu…”, a na stronie w sekcji napędu na karcie składnika.",
            kod="ksiegi.naped_brak",
        )
    emisja_co2: int | None = wiersz["emisja_co2"]
    przeglad = _przeglad_odpisow(conn, srodek_trwaly_id=srodek_trwaly_id, naped=naped, emisja_co2=emisja_co2)
    naprawy, decyzje, zlozony_cit8 = _podzial_odpisow(przeglad)
    reczne = _reczne_w_planie(conn, naprawy, decyzje)
    dane = _dane_planu(srodek_trwaly_id, naped, emisja_co2, naprawy, decyzje, zlozony_cit8, przeglad.bez_reguly, reczne)
    kod = plan_zmiany.kod_planu(dane)
    tekst = _tekst_podgladu(
        srodek_trwaly_id, naped, emisja_co2, naprawy, decyzje, zlozony_cit8, przeglad.bez_reguly, reczne, kod
    )
    return PlanNaprawyLimitu(
        srodek_trwaly_id=srodek_trwaly_id,
        naprawy=naprawy,
        decyzje=decyzje,
        zlozony_cit8=zlozony_cit8,
        bez_reguly=przeglad.bez_reguly,
        reczne=reczne,
        kod=kod,
        dane=dane,
        tekst=tekst,
    )


def plan_naprawy_limitu_samochodu(conn: sqlite3.Connection, *, srodek_trwaly_id: int) -> PlanNaprawyLimitu:
    """Podgląd naprawy nkup z limitu odpisów samochodu. Nic nie zapisuje: napęd i emisję czyta z karty składnika,
    odpisy i ich nkup z ewidencji różnic. Zatwierdzenie przyjmuje kod tylko dla tego samego stanu."""
    return _plan_naprawy_limitu(conn, srodek_trwaly_id=srodek_trwaly_id)


def miesiace_nkup_do_naprawy(conn: sqlite3.Connection, *, okres_id: int) -> tuple[tuple[int, str], ...]:
    """Odpisy samochodu osobowego z nkup do naprawy w okresie jako pary (składnik, miesiąc). Czysty odczyt: to te same
    miesiące, które podgląd naprawy pokazuje do naprawy programem. Decyzje człowieka i okresy zamknięte są poza listą,
    bo programem się ich nie naprawi."""
    wynik: list[tuple[int, str]] = []
    ids = [int(r[0]) for r in conn.execute("SELECT id FROM srodek_trwaly WHERE naped_samochodu IS NOT NULL ORDER BY id")]
    for srodek_trwaly_id in ids:
        if not _samochod_osobowy_do_naprawy(conn, srodek_trwaly_id):
            continue
        plan = _plan_naprawy_limitu(conn, srodek_trwaly_id=srodek_trwaly_id)
        wynik.extend((srodek_trwaly_id, o.miesiac) for o in plan.naprawy if o.okres_id == okres_id)
    return tuple(wynik)


def zatwierdz_naprawe_limitu_samochodu(
    conn: sqlite3.Connection, *, kontekst: Kontekst, srodek_trwaly_id: int, kod: str
) -> WynikNaprawyLimitu:
    """Zapisuje naprawę z podglądu: wszystkie kroki albo żaden. Plan liczy się od nowa w tej samej transakcji, a gdy
    jego kod nie zgadza się z podanym, odmawia bez zapisu. Usuwanie i dopisywanie idą przez te same funkcje co
    `cit roznica usun` i `cit roznica dodaj`, więc odmowy i wpisy w ewidencji są takie same jak przy ręcznej drodze."""
    # Import w ciele funkcji: `uslugi.cit` ciągnie `zdarzenia_podmiotu`, a ten łańcuch wraca do tego modułu.
    from eliczydlo.uslugi import cit as uslugi_cit

    with operacja(conn, kontekst), transakcja(conn):
        plan = _plan_naprawy_limitu(conn, srodek_trwaly_id=srodek_trwaly_id)
        if not plan.naprawy:
            raise NieprawidloweDaneError(
                "Nie ma nkup do naprawy, więc nie ma czego zatwierdzić. "
                f"{_powod_braku_naprawy(plan.decyzje, plan.zlozony_cit8, plan.bez_reguly)} Nic nie zapisano. "
                f"Podgląd: `ksiegi amortyzacja limit-samochodu --srodek {srodek_trwaly_id}`.",
                kod="ksiegi.naprawa_pusta",
            )
        if kod.strip() != plan.kod:
            raise NieprawidloweDaneError(
                "Stan zmienił się od podglądu, więc plan jest nieaktualny: zrób plan od nowa, pokaż podgląd jeszcze raz "
                f"(`ksiegi amortyzacja limit-samochodu --srodek {srodek_trwaly_id}`). Nic nie zapisano.",
                kod="ksiegi.naprawa_kod",
            )
        usuniete: list[int] = []
        dopisane: list[tuple[int, str, Decimal]] = []
        for o in plan.naprawy:
            for id_roznicy, _kwota in o.wpisane:
                uslugi_cit.usun_roznice(conn, kontekst=kontekst, roznica_id=id_roznicy)
                usuniete.append(id_roznicy)
            if o.nkup > 0:
                uslugi_cit.sprawdz_dekret_reczny(
                    conn,
                    okres_id=o.okres_id,
                    rodzaj="nkup",
                    dekret_id=o.dekret_id,
                    podstawa_prawna=PODSTAWA_NKUP_LIMIT_ODPISU,
                    dra=False,
                    inny_koszt_niz_limit_samochodu=False,
                    data_ujecia=o.dzien,
                )
                id_nowy = uslugi_cit.zapisz_nkup_bez_dra(
                    conn,
                    kontekst=kontekst,
                    okres_id=o.okres_id,
                    data_ujecia=o.dzien,
                    kwota=o.nkup,
                    opis=_opis_nkupu_odpisu(o, srodek_trwaly_id),
                    podstawa_prawna=PODSTAWA_NKUP_LIMIT_ODPISU,
                    dekret_id=o.dekret_id,
                )
                dopisane.append((id_nowy, o.miesiac, o.nkup))
        core_dziennik.zapisz(
            conn,
            operacja="naprawa_limitu_odpisu_samochodu",
            encja="srodek_trwaly",
            encja_id=srodek_trwaly_id,
            dane_przed=plan.dane,
            dane_po={
                "kod": plan.kod,
                "usuniete": usuniete,
                "dopisane": [[id_roznicy, miesiac, _kwota_tekst(kwota)] for id_roznicy, miesiac, kwota in dopisane],
            },
        )
    return WynikNaprawyLimitu(
        srodek_trwaly_id=srodek_trwaly_id,
        kod=plan.kod,
        usuniete=tuple(usuniete),
        dopisane=tuple(dopisane),
        tekst=_tekst_wyniku(srodek_trwaly_id, plan.kod, tuple(usuniete), tuple(dopisane)),
    )


# ---------------------------------------------------------------------
# Polityka rachunkowości, zamknięcie okresu i sprawozdanie
#
# Trzy czynności, jedna zasada: program nie wybiera za jednostkę. Wariant
# sprawozdania i zakres uproszczeń biorą się z `polityka_rachunkowosci`,
# a nie z argumentu wywołania ani z wartości domyślnej — dlatego
# `sprawozdanie` NIE ma parametru „wariant" i mieć go nie będzie.
# ---------------------------------------------------------------------


def ustal_polityke_rachunkowosci(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    uchwala_data: date,
    uchwala_oznaczenie: str,
    zalacznik_sprawozdania: ZalacznikSprawozdania,
    wariant_rzis: WariantRzis,
    odroczony_podatek: OdroczonyPodatek,
    amortyzacja_bilansowa: AmortyzacjaBilansowa,
    prog_istotnosci_rmk: Decimal,
    leasing: Leasing,
    rachunek_przeplywow: RachunekPrzeplywow,
    konto_emerytalne: str | None = None,
    metoda_wyceny: str | None = None,
) -> int:
    """Zapisuje politykę rachunkowości obowiązującą od wskazanego dnia.
    Poprzednia zostaje domknięta, nie nadpisana; wiersz startujący w tym samym dniu co
    niezamknięty okres zostaje zastąpiony. Zamknięte okresy blokują zmianę swoich dni."""
    with operacja(conn, kontekst):
        return ksiegi_polityka.ustal(
            conn,
            obowiazuje_od=obowiazuje_od,
            uchwala_data=uchwala_data,
            uchwala_oznaczenie=uchwala_oznaczenie,
            zalacznik_sprawozdania=zalacznik_sprawozdania,
            wariant_rzis=wariant_rzis,
            odroczony_podatek=odroczony_podatek,
            amortyzacja_bilansowa=amortyzacja_bilansowa,
            prog_istotnosci_rmk=prog_istotnosci_rmk,
            leasing=leasing,
            rachunek_przeplywow=rachunek_przeplywow,
            konto_emerytalne=konto_emerytalne,
            metoda_wyceny=metoda_wyceny,
        )


def polityka_rachunkowosci(
    conn: sqlite3.Connection, *, na_dzien: date
) -> PolitykaRachunkowosci | None:
    """Polityka obowiązująca danego dnia albo `None`. Czysty odczyt, i
    świadomie ten, który NIE odmawia: ekran ma prawo zapytać „czy jest?"
    bez łapania wyjątku, a odmowa należy do czynności, które bez polityki
    nie mają jak się odbyć (zamknięcie okresu, sprawozdanie)."""
    return ksiegi_polityka.obowiazujaca_lub_brak(conn, na_dzien)


def historia_polityki(conn: sqlite3.Connection) -> list[PolitykaRachunkowosci]:
    """Wszystkie polityki od najstarszej. Czysty odczyt."""
    return ksiegi_polityka.historia(conn)


def eksportuj_dokumentacje_polityki(
    cfg: Konfiguracja, conn: sqlite3.Connection, *, kontekst: Kontekst, na_dzien: date
) -> Path:
    """Wydruk dokumentacji polityki do `20_BIEZACE/{rok}/ksiegi/`, ze śladem w dzienniku zdarzeń.

    Tryb jak przy wydruku dziennika: nadpisanie idzie do `dane_przed`, bo druga
    wersja dokumentacji to inny dokument, a bez śladu nie wiadomo, która wyszła."""
    tekst = ksiegi_dokumentacja.tekst(
        conn,
        na_dzien=na_dzien,
        nazwa_jednostki=_nazwa_podmiotu(conn),
        nazwa_programu=f"eLiczydło {wersja_programu}",
    )
    katalog = cfg.sciezka("biezace") / str(na_dzien.year) / "ksiegi"
    sciezka = katalog / f"dokumentacja-polityki-{na_dzien.isoformat()}.txt"
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="dokumentacja_polityki",
                encja="polityka_rachunkowosci",
                sciezka=sciezka,
                bajty=tekst.encode("utf-8"),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "na_dzien": na_dzien.isoformat(),
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka


def _dzis() -> date:
    return zegar.teraz().date()


def zamknij_okres(
    conn: sqlite3.Connection, *, kontekst: Kontekst, okres_id: int
) -> WynikZamknieciaOkresu:
    """Zamyka okres obrotowy: przeksięgowuje wynik na konto 860,
    pieczętuje zestawieniem obrotów i sald, blokuje dalsze księgowanie.

    Okno, strona i CLI zamykają okres przez `uslugi.rozliczenie.zamknij_okres_obrotowy`, która najpierw
    sprawdza bramkę `waliduj_gotowosc_okresu_obrotowego`. Ta funkcja jest
    zamknięciem bez bramki i nie wolno jej wołać z klienta. Tak samo jak
    `uslugi.kpir.zamknij_miesiac_i_eksportuj` jest jedyną drogą do
    zamknięcia miesiąca KPiR. Sama nieodwracalność stoi jednak niżej, w
    wyzwalaczach migracji 0036: warstwa usług pilnuje koperty i
    kolejności, nie granicy.

    Odmawia też, gdy nkup z limitu samochodu w okresie nie jest naprawiony: pieczęć odcina okres, więc
    podatek liczony z tego nkup zostałby na zawsze. Komunikat jest ten sam co przy liczeniu CIT."""
    with operacja(conn, kontekst):
        okres = ksiegi_model.okres_po_id(conn, okres_id)
        if _dzis() <= okres.data_do:
            raise KsiegiError(
                f"Okres obrotowy „{okres.nazwa}” kończy się {okres.data_do.isoformat()}. Księgi zamyka się na dzień "
                "kończący rok obrotowy (art. 12 ust. 2 ustawy o rachunkowości), a zamknięcia nie da się cofnąć.",
                kod="ksiegi.okres_trwa",
            )
        # Import w ciele funkcji: `uslugi.cit` ciągnie ten moduł przez łańcuch importów.
        from eliczydlo.uslugi import cit as uslugi_cit

        uslugi_cit.wymagaj_aktualnego_nkup_limitu(conn, okres_id=okres_id, do_miesiaca=None)
        _wymagaj_kompletnych_ksiag(conn, okres)
        return ksiegi_zamkniecie.zamknij_okres(conn, okres_id=okres_id)


#: Pierwsza droga dla zakupu z KSeF bez czytelnego XML. `backup zrzut` kopiuje tylko bazę, więc kopia katalogu faktur
#: musi być osobna albo plik trzeba pobrać z aplikacji KSeF po numerze KSeF.
PRZYWROC_XML_ZAKUPU = (
    "przywróć plik XML tej faktury z własnej kopii katalogu faktur pod ścieżkę zapisaną w bazie albo pobierz go "
    "z aplikacji KSeF po numerze KSeF (`backup zrzut` kopiuje tylko bazę)"
)


def wyjscie_bez_xml_zakupu(conn: sqlite3.Connection, faktura: ksef_widok.WierszFakturyZakupu) -> str:
    """Droga wyjścia dla zakupu z KSeF bez czytelnego XML. Zamknięcie okresu i bramka miesiąca piszą to samo.

    Bez XML nie wiadomo, w którym miesiącu leży koszt. Zwykła faktura: przywrócić XML i zadekretować. Gdy kopii nie ma:
    dekret bez prawa do odliczenia VAT (koszt datą wystawienia, tylko faktury w złotych) albo pominięcie z powodem.
    Korekta zaliczki (KOR_ZAL) nie ma dekretu, więc idzie drogą ręczną."""
    if faktura.rodzaj_faktury == "KOR_ZAL":
        return f"{PRZYWROC_XML_ZAKUPU}, potem: {uslugi_ksiegi_dokumenty.droga_korekty_zaliczki(conn, faktura.id)}"
    if faktura.rodzaj_faktury == "ZAL":
        # Zaliczka nie ma dnia wykonania ani kosztu, więc jej dekret idzie na konto zaliczek, nie na konto kosztu.
        return f"{PRZYWROC_XML_ZAKUPU}, potem zadekretuj `ksiegi dekret zakup --faktura-id {faktura.id} --konto-zaliczek KONTO`"
    return (
        f"{PRZYWROC_XML_ZAKUPU}, potem zadekretuj `ksiegi dekret zakup --faktura-id {faktura.id}`. "
        "Gdy takiej kopii nie ma: "
        f"`ksiegi dekret zakup --faktura-id {faktura.id} --odliczenie brak` (z --konto-kosztu, --termin i --srodek-trwaly) "
        "daje brak odliczenia VAT i koszt datą wystawienia, ale tylko dla faktury w złotych; "
        f"`ksef pomin --faktura-id {faktura.id} --powod TEKST` wyłącza ją z zamknięcia i wysyłki "
        f"(cofa `ksef cofnij-pominiecie --faktura-id {faktura.id}`)."
    )


def _wymagaj_kompletnych_ksiag(conn: sqlite3.Connection, okres: OkresObrotowy) -> None:
    """Odmowa przed pieczęć, gdy w okresie zostały faktury bez dekretu albo raty bez odpisu.

    Pieczęć jest nieodwracalna, a po niej nie wejdzie już żaden dekret do okresu (wyzwalacze
    migracji 0036). Faktura sprzedaży bez dekretu, także wysłana do KSeF, albo rata bilansowa
    bez odpisu zostałaby poza księgami na zawsze, więc okres się nie zamyka, dopóki tego nie ma.
    Faktura bez daty wystawienia nie należy do żadnego okresu, więc też blokuje: zamknięcie nie może
    jej po cichu pominąć.
    """
    # Sprzedaż wchodzi do ksiąg pod datą sprzedaży (dekret datuje się nią, `zadekretuj_fakture_sprzedazy`),
    # więc okres pilnuje obu dat: wystawienia i sprzedaży. Sama data wystawienia przepuściłaby sprzedaż
    # z 31.12 wystawioną 5.01, która zostałaby poza zamkniętym rokiem.
    niezaksiegowane = [
        f
        for f in uslugi_ksiegi_dokumenty.niezaksiegowane_w_ksiegach(conn)
        if f.brak_kpir
        and (
            f.data_wystawienia is None
            or okres.data_od <= f.data_wystawienia <= okres.data_do
            or (f.data_sprzedazy is not None and okres.data_od <= f.data_sprzedazy <= okres.data_do)
        )
    ]
    if niezaksiegowane:
        numery = ", ".join(f.numer for f in niezaksiegowane)
        raise KsiegiError(
            f"W okresie „{okres.nazwa}” zostały faktury bez dekretu w księgach: {numery}. "
            "Po zamknięciu nie da się ich zaksięgować w tym okresie, a przychód albo koszt "
            "znikniełby z bilansu i CIT. Zadekretuj je przed zamknięciem.",
            kod="ksiegi.okres_faktury_niezaksiegowane",
        )

    # Zakup wchodzi do okresu dniem, którym dekret go datuje (`data_ksiegowa_zakupu`): dniem operacji, a gdy ten
    # leży w okresie już zamkniętym, dniem wystawienia. Faktura wystawiona po końcu roku za usługę z roku
    # zamykanego ma wystawienie w roku po `data_do`, stąd rok po `data_do` w przeglądzie.
    zakupy = [
        z
        for rok in range(okres.data_od.year, okres.data_do.year + 2)
        for z in ksef_widok.faktury_zakupu_roku(conn, rok)
        if z.mozna_zaksiegowac
        and not ksef_widok.wykonanie_nieustalone(z)
        and okres.data_od <= ksef_widok.data_ksiegowa_zakupu(conn, z) <= okres.data_do
    ]
    # Zakup bez dnia wykonania (XML nie daje się odczytać) nie ma dnia operacji, więc może leżeć w każdym okresie,
    # który zaczyna się nie później niż jego wystawienie. Program go nie datuje wystawieniem: zamknięcie odmawia.
    bez_wykonania = ksef_widok.zakupy_bez_wykonania_od(conn, okres.data_od)
    if zakupy or bez_wykonania:
        numery = ", ".join(z.numer_faktury for z in zakupy)
        # Korekta zaliczki (KOR_ZAL) nie ma dekretu, który program zdejmuje, więc kontrola nazywa drogę ręczną.
        korekty = "".join(
            f" Korekta zaliczki {z.numer_faktury} (KOR_ZAL): {uslugi_ksiegi_dokumenty.droga_korekty_zaliczki(conn, z.id)}"
            for z in zakupy
            if z.rodzaj_faktury == "KOR_ZAL"
        )
        czesci: list[str] = []
        if zakupy:
            czesci.append(
                f"W okresie „{okres.nazwa}” zostały faktury zakupu pobrane z KSeF, jeszcze niezaksięgowane: "
                f"{numery}. Po zamknięciu koszt nie wejdzie do ksiąg tego okresu. Zadekretuj je przed zamknięciem.{korekty}"
            )
        if bez_wykonania:
            numery_bez = ", ".join(z.numer_faktury for z in bez_wykonania)
            drogi = " ".join(f"{z.numer_faktury}: {wyjscie_bez_xml_zakupu(conn, z)}" for z in bez_wykonania)
            czesci.append(
                f"W okresie „{okres.nazwa}” są faktury zakupu z KSeF bez czytelnego pliku XML: {numery_bez}. "
                "Bez XML nie wiadomo, w którym okresie leży koszt, a może to ten okres, więc program nie zamyka go "
                f"bez tych faktur. CO ZROBIĆ: {drogi} Potem ponów zamknięcie."
            )
        raise KsiegiError(" ".join(czesci), kod="ksiegi.okres_faktury_zakupu_niezaksiegowane")

    miesiac_od = okres.data_od.strftime("%Y-%m")
    miesiac_do = okres.data_do.strftime("%Y-%m")
    skladniki = conn.execute(
        "SELECT id, nazwa, stawka_amortyzacji_bilansowa FROM srodek_trwaly ORDER BY id"
    ).fetchall()
    for srodek_id, nazwa, stawka_bilansowa in skladniki:
        w_okresie = [
            r
            for r in ksiegi_amortyzacja.plan_amortyzacji(conn, int(srodek_id))
            if miesiac_od <= r.miesiac <= miesiac_do
        ]
        if stawka_bilansowa is None:
            if any(r.kwota_podatkowa > 0 for r in w_okresie):
                raise KsiegiError(
                    f"Składnik {srodek_id} („{nazwa}”) nie ma stawki bilansowej, a w okresie „{okres.nazwa}” "
                    "ma ratę amortyzacji. Bez stawki nie ma odpisu do zaksięgowania, więc okres się nie "
                    "zamyka. Wpisz stawkę bilansową (`ksiegi amortyzacja stawka`).",
                    kod="ksiegi.okres_stawka_bilansowa_brak",
                )
            continue
        brakujace = [r.miesiac for r in w_okresie if r.kwota_bilansowa > 0 and not r.zaksiegowany]
        if brakujace:
            raise KsiegiError(
                f"Składnik {srodek_id} („{nazwa}”) nie ma odpisu bilansowego za miesiące: "
                f"{', '.join(brakujace)}. Okres „{okres.nazwa}” nie zamknie się, dopóki raty nie zostaną "
                "zaksięgowane (`srodki-trwale odpis`); po pieczęci nie da się ich już wpisać.",
                kod="ksiegi.okres_brak_raty_amortyzacji",
            )


def wycen_zobowiazania_walutowe(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    pobierz_kurs: Callable[[str, date], WynikKursu],
) -> ksiegi_wycena.WynikWyceny:
    """Wycena zobowiązań w walucie obcej na dzień bilansowy okresu (`ksiegi wycena zobowiazania`).

    Jedna funkcja dla CLI, okna, strony i zadania workera. Kursy NBP idą przez sieć, więc pobiera się je
    PRZED transakcją zapisu: transakcja nie może czekać na NBP i blokować bazy. Pozycje czyta się ponownie
    w transakcji (`ksiegi_wycena.wycen`). Dekret odwracający, wiersz wyceny i wpisy ewidencji CIT są w tej
    samej transakcji: albo wszystkie, albo żadne. Art. 15a ust. 2 i 3 ustawy o CIT uznaje różnicę dopiero
    przy zapłacie, więc wycena i jej odwrócenie są poza podstawą w obu latach.
    """
    with operacja(conn, kontekst):
        okres = ksiegi_model.okres_po_id(conn, okres_id)
        if ksiegi_zamkniecie.czy_zamkniety(conn, okres_id):
            raise KsiegiError(
                f"Okres „{okres.nazwa}” jest zamknięty, więc wyceny nie da się już wpisać: "
                "pieczęć zamknięcia odcina dekrety tego okresu.",
                kod="ksiegi.wycena_okres_zamkniety",
            )
        waluty = ksiegi_wycena.waluty_do_wyceny(conn, dzien=okres.data_do)
        if waluty:
            ksiegi_wycena.wymagaj_okresu_nastepnego(conn, dzien=okres.data_do)
        kursy = {waluta: pobierz_kurs(waluta, okres.data_do) for waluta in waluty}
        with transakcja(conn):
            wynik = ksiegi_wycena.wycen(conn, dzien=okres.data_do, kursy=kursy)
            for w in wynik.wyceny:
                if w.roznica == 0 or w.dekret_wyceny_id is None or w.dekret_odwrocenia_id is None:
                    continue
                _ewidencja_cit_wyceny(
                    conn,
                    w,
                    okres_id=okres.id,
                    okres_odwrocenia_id=_okres_od(conn, w.odwrocenie_dzien),
                )
    return wynik


def _okres_od(conn: sqlite3.Connection, data_od: date) -> int:
    """Identyfikator okresu zaczynającego się tego dnia. Wyceń sprawdza jego istnienie przed zapisem."""
    wiersz = conn.execute("SELECT id FROM okres_obrotowy WHERE data_od = ?", (data_od.isoformat(),)).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Brak okresu obrotowego od {data_od.isoformat()}.", kod="ksiegi.wycena_brak_okresu_nastepnego"
        )
    return int(wiersz[0])


def _ewidencja_cit_wyceny(
    conn: sqlite3.Connection,
    w: ksiegi_wycena.Wycena,
    *,
    okres_id: int,
    okres_odwrocenia_id: int,
) -> None:
    """Dwa wiersze ewidencji różnic: wycena i jej odwrócenie, z tym samym kierunkiem co w księgach.

    Strata na 755 to koszt, którego podatek nie uznaje, więc dodaje się go do dochodu (nkup), a jej
    odwrócenie to przychód księgowy, który nie jest przychodem podatkowym (przychód niepodatkowy,
    charakter przejściowy). Zysk na 750 idzie odwrotnie. Stąd każda para znosi się w podstawie.
    """
    kwota = abs(w.roznica)
    podstawa = "art. 15a ust. 2 i 3 ustawy o CIT"
    if w.roznica > 0:
        rodzaj_wyceny: podatki_cit.RodzajRoznicy = "nkup"
        charakter_wyceny: str | None = None
        rodzaj_odwrocenia: podatki_cit.RodzajRoznicy = "przychod_niepodatkowy"
        charakter_odwrocenia: str | None = "przejsciowy"
    else:
        rodzaj_wyceny = "przychod_niepodatkowy"
        charakter_wyceny = "przejsciowy"
        rodzaj_odwrocenia = "nkup"
        charakter_odwrocenia = None
    podatki_cit.zapisz_roznice(
        conn,
        okres_id=okres_id,
        data_ujecia=w.dzien,
        rodzaj=rodzaj_wyceny,
        kwota=kwota,
        opis=f"Wycena zobowiązania w {w.waluta} na dzień bilansowy {w.dzien.isoformat()} "
        f"(kurs NBP {w.kurs}, tabela {w.tabela_nbp}): różnica niezrealizowana",
        podstawa_prawna=podstawa,
        dekret_id=w.dekret_wyceny_id,
        charakter=charakter_wyceny,
    )
    podatki_cit.zapisz_roznice(
        conn,
        okres_id=okres_odwrocenia_id,
        data_ujecia=w.odwrocenie_dzien,
        rodzaj=rodzaj_odwrocenia,
        kwota=kwota,
        opis=f"Odwrócenie wyceny zobowiązania w {w.waluta} z dnia {w.dzien.isoformat()}: różnica niezrealizowana",
        podstawa_prawna=podstawa,
        dekret_id=w.dekret_odwrocenia_id,
        charakter=charakter_odwrocenia,
    )


def cofnij_wycene_zobowiazania(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    wycena_id: int,
) -> ksiegi_wycena.Wycena:
    """Cofa wycenę stornem (`ksiegi wycena cofnij`): kasuje wpisy ewidencji CIT obu dekretów, potem
    wiersz wyceny i storno dekretów, w jednej transakcji."""
    with operacja(conn, kontekst), transakcja(conn):
        w = ksiegi_wycena.wycena_po_id(conn, wycena_id)
        for dekret_id in (w.dekret_wyceny_id, w.dekret_odwrocenia_id):
            if dekret_id is None:
                continue
            for wiersz in conn.execute(
                "SELECT id FROM roznica_podatkowa WHERE dekret_id = ?", (dekret_id,)
            ).fetchall():
                podatki_cit.usun_roznice(conn, int(wiersz[0]))
        return ksiegi_wycena.cofnij(conn, wycena_id=wycena_id)


def wyceny_zobowiazan(conn: sqlite3.Connection, *, okres_id: int) -> list[ksiegi_wycena.Wycena]:
    """Wyceny zapisane na dzień bilansowy okresu (odczyt dla CLI, okna i strony, bez zapisu)."""
    return ksiegi_wycena.wyceny_na_dzien(conn, ksiegi_model.okres_po_id(conn, okres_id).data_do)


def rozlicz_wynik_finansowy(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    data_operacji: date,
    konto_docelowe: str,
    opis: str,
) -> int:
    """Przenosi saldo konta 860 na 820 albo wprost na 801 — pod datą
    uchwały o podziale wyniku, w okresie wtedy OTWARTYM.

    `konto_docelowe` bez wartości domyślnej: podział wyniku jest
    decyzją organu zatwierdzającego, a domyślne konto byłoby uchwałą
    napisaną przez program."""
    with operacja(conn, kontekst):
        return ksiegi_zamkniecie.rozlicz_wynik(
            conn,
            data_operacji=data_operacji,
            konto_docelowe=konto_docelowe,
            opis=opis,
        )


def pieczec_okresu(conn: sqlite3.Connection, okres_id: int) -> sqlite3.Row | None:
    """Wiersz pieczęci zamknięcia okresu albo `None`. Czysty odczyt."""
    return ksiegi_zamkniecie.pieczec(conn, okres_id)


def _wymagaj_roku_poprzedniego(cfg: Konfiguracja, conn: sqlite3.Connection, spr: Sprawozdanie) -> None:
    """Odmowa bez roku poprzedniego z datą powstania spółki; reguła w `zdarzenia_podmiotu`."""
    # Import w ciele funkcji: `zdarzenia_podmiotu` ciągnie `uslugi.ustawienia` i łańcuch
    # usług księgowych, który wraca do tego modułu.
    from eliczydlo.uslugi import zdarzenia_podmiotu

    poczatek = zdarzenia_podmiotu.poczatek_spolki_zrodlo(cfg, conn)
    ksiegi_sprawozdanie.wymagaj_roku_poprzedniego(
        spr,
        poczatek_spolki=None if poczatek is None else poczatek.data,
        data_z_configu=poczatek is not None and poczatek.z_configu,
        data_krs=None if poczatek is None else poczatek.krs,
    )


def sprawozdanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    na_dzien: date | None = None,
) -> Sprawozdanie:
    """Bilans i RZiS okresu, w wariancie wskazanym przez politykę
    rachunkowości.

    Kontrola aktywa = pasywa NIE jest tu wołana — tak samo jak przy
    `obroty_i_salda`. Wołający dostaje sprawozdanie razem z metodą
    `sprawdz` i decyduje, czy niezgodność ma zatrzymać jego pracę, czy
    zostać pokazana jako to, czym jest.

    Na koniec okresu bez kolumny roku poprzedniego odmawia, gdy spółka
    istniała przed tym okresem (`wymagaj_roku_poprzedniego`)."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=okres, na_dzien=na_dzien)
    _wymagaj_roku_poprzedniego(cfg, conn, spr)
    # Załączniki nr 4 i 5 są uproszczeniem tylko dla jednostki mikro i małej. Spółka
    # ponad progami małej go nie dostaje, więc odmowa jest tu, a nie w kliencie.
    if _ocena(cfg, conn, okres=okres, sprawozdanie=spr, kurs_eur=None).kategoria == "inna":
        raise KsiegiError(
            f"Załącznik nr {spr.zalacznik} (jednostka mikro albo mała) nie dotyczy spółki ponad progami małej: "
            "według progów z art. 3 ust. 1 pkt 1b ustawy o rachunkowości okres "
            f"„{okres.nazwa}” kwalifikuje ją jako jednostkę średnią lub dużą. Wybierz "
            "załącznik właściwy dla tej kategorii w polityce rachunkowości.",
            kod="ksiegi.zalacznik_ponad_progi",
        )
    return spr


#: Zatrudnienie na pełne etaty (art. 3 ust. 1 pkt 1a lit. c, pkt 1b lit. c).
#: Ten sam obraz kartoteki płac dla każdego miesiąca okresu jest liczony w
#: `_zatrudnienie_okresu`; ta stała to tylko nazwa źródła w wyniku.
ZRODLO_KARTOTEKA = "kartoteka"
ZRODLO_OSWIADCZENIE = "oswiadczenie"


@dataclass(frozen=True)
class OcenaJednostki:
    """Status jednostki i wielkości, na których stoi, oraz pozycje do zrobienia
    przed zatwierdzeniem. `obowiazek_badania` to `None`, gdy brakuje kursu
    z dnia bilansowego roku poprzedniego: program nie zgaduje kursu.

    `pewnie_co_najmniej_mala` odróżnia „nieustalona” od niepewnej małej: przy mikro niepewnym
    i małej pewnej załącznik 5 jest jeszcze możliwy."""

    kategoria: str
    pewnie_co_najmniej_mala: bool
    biezacy: DaneProgow
    zrodlo_zatrudnienia: str
    poprzedni: DaneProgow | None
    zrodlo_zatrudnienia_poprzedniego: str | None
    obowiazek_badania: bool | None
    pozycje: tuple[str, ...]


def _miesiace_okresu(okres: OkresObrotowy) -> list[str]:
    """Miesiące kalendarzowe okresu jako „RRRR-MM”, od pierwszego do ostatniego."""
    miesiace: list[str] = []
    rok, miesiac = okres.data_od.year, okres.data_od.month
    while (rok, miesiac) <= (okres.data_do.year, okres.data_do.month):
        miesiace.append(f"{rok:04d}-{miesiac:02d}")
        rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
    return miesiace


def _etaty_wymiaru(wymiar: str) -> Decimal:
    """„licznik/mianownik” z kartoteki na ułamek etatu."""
    licznik, _, mianownik = wymiar.partition("/")
    return Decimal(licznik) / Decimal(mianownik)


def _zatrudnienie_okresu(conn: sqlite3.Connection, okres: OkresObrotowy) -> tuple[Decimal, str]:
    """Średnioroczne zatrudnienie w etatach: suma stanów miesięcznych / liczba miesięcy.

    Stan miesiąca to suma wymiarów umów o pracę obejmujących ten miesiąc, z jedną
    pozycją na osobę (najwyższy wymiar, gdy umów kilka). Gdy kartoteka nie ma
    żadnej umowy o pracę w okresie, źródłem jest oświadczenie kierownika. Gdy
    brak obu, sprawozdanie odmawia: zero etatów to wartość, której program nie zgaduje."""
    miesiace = _miesiace_okresu(okres)
    suma = Decimal("0")
    kartoteka_ma_umowy = False
    for miesiac in miesiace:
        wymiary: dict[int, Decimal] = {}
        for umowa in place_kartoteka.umowy_w_miesiacu(conn, miesiac):
            if umowa.rodzaj != "umowa_o_prace":
                continue
            kartoteka_ma_umowy = True
            if umowa.wymiar_etatu is None:
                raise KsiegiError(
                    f"Umowa o pracę osoby z kartoteki ({miesiac}) nie ma wymiaru etatu, "
                    "a bez wymiaru nie da się policzyć zatrudnienia. Uzupełnij wymiar w kartotece.",
                    kod="ksiegi.zatrudnienie_brak_wymiaru",
                )
            etat = _etaty_wymiaru(umowa.wymiar_etatu)
            wymiary[umowa.ubezpieczony_id] = max(
                wymiary.get(umowa.ubezpieczony_id, Decimal("0")), etat
            )
        suma += sum(wymiary.values(), Decimal("0"))
    if kartoteka_ma_umowy:
        return suma / Decimal(len(miesiace)), ZRODLO_KARTOTEKA
    wiersz = conn.execute(
        "SELECT zatrudnienie FROM sprawozdanie_zatrudnienie WHERE okres_id = ?",
        (okres.id,),
    ).fetchone()
    if wiersz is None:
        raise KsiegiError(
            f"Brak średniorocznego zatrudnienia dla okresu „{okres.nazwa}”: kartoteka płac "
            "nie ma umów o pracę, a oświadczenia nie ma. Wpisz zatrudnienie oświadczeniem "
            "kierownika (komenda „ksiegi zatrudnienie”).",
            kod="ksiegi.brak_zatrudnienia",
        )
    return Decimal(wiersz[0]), ZRODLO_OSWIADCZENIE


def _dane_roku(
    conn: sqlite3.Connection,
    okres: OkresObrotowy,
    sprawozdanie: Sprawozdanie,
    *,
    poprzedni: bool,
) -> tuple[DaneProgow, str]:
    aktywa, przychody = ksiegi_sprawozdanie.aktywa_i_przychody(sprawozdanie, poprzedni=poprzedni)
    zatrudnienie, zrodlo = _zatrudnienie_okresu(conn, okres)
    return DaneProgow(aktywa, przychody, zatrudnienie), zrodlo


def _poczatek_dzialalnosci(cfg: Konfiguracja, conn: sqlite3.Connection) -> date | None:
    # Import w ciele funkcji: ten sam powód co w `_wymagaj_roku_poprzedniego`.
    from eliczydlo.uslugi import zdarzenia_podmiotu

    return zdarzenia_podmiotu.poczatek_spolki(cfg, conn)


def _status_roku_poprzedniego(conn: sqlite3.Connection, okres_id: int) -> ksiegi_sprawozdanie.KategoriaJednostki | None:
    """Status podany przez człowieka dla roku poprzedzającego okres, albo `None`, gdy go nie podano."""
    wiersz = conn.execute(
        "SELECT kategoria FROM status_poprzedniego_roku WHERE okres_id = ?", (okres_id,)
    ).fetchone()
    if wiersz is None:
        return None
    if wiersz[0] == "mikro":
        return "mikro"
    if wiersz[0] == "mala":
        return "mala"
    return "inna"


def _dane_okresu(conn: sqlite3.Connection, okres: OkresObrotowy) -> DaneProgow:
    """Wielkości progowe okresu z jego sprawozdania na koniec okresu."""
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=okres, na_dzien=None)
    dane, _zrodlo = _dane_roku(conn, okres, spr, poprzedni=False)
    return dane


def _lata_statusu(
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    sprawozdanie: Sprawozdanie,
    biezacy: DaneProgow,
    poprzedni: DaneProgow | None,
    poczatek: date | None,
) -> tuple[tuple[DaneProgow, ...] | None, ksiegi_sprawozdanie.KategoriaJednostki | None]:
    """Lata, na których liczy się status, i status najstarszego z nich, albo `(None, None)`, gdy status jest nieznany.

    Bez roku poprzedniego liczy się sam bieżący rok: jednostka rozpoczynająca działalność ocenia się według
    roku, w którym ją zaczęła (brak roku poprzedniego z datą powstania odmawia `wymagaj_roku_poprzedniego`).
    Gdy księgi mają wszystkie lata od początku działalności (ciąg kolejnych okresów zaczynający się w dniu,
    w którym spółka zaczęła działać), status liczy się kolejno od pierwszego roku, a status pierwszego to `None`.
    W pozostałych przypadkach liczy się od roku poprzedniego, którego status podaje człowiek. Bez tego statusu: `(None, None)`."""
    if poprzedni is None:
        return (biezacy,), None
    okresy = sorted(
        (o for o in ksiegi_model.okresy(conn) if o.data_do <= okres.data_do), key=lambda o: o.data_od
    )
    ciagle = all(
        a.data_do + timedelta(days=1) == b.data_od for a, b in zip(okresy, okresy[1:])
    )
    if poczatek is not None and ciagle and okresy and okresy[0].data_od <= poczatek <= okresy[0].data_do:
        lata: list[DaneProgow] = []
        for o in okresy:
            if o.id == okres.id:
                lata.append(biezacy)
            elif sprawozdanie.okres_poprzedni is not None and o.id == sprawozdanie.okres_poprzedni.id:
                lata.append(poprzedni if poprzedni is not None else _dane_okresu(conn, o))
            else:
                lata.append(_dane_okresu(conn, o))
        return tuple(lata), None
    status = _status_roku_poprzedniego(conn, okres.id)
    if status is None:
        return None, None
    return (poprzedni, biezacy), status


def _ocena(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    okres: OkresObrotowy,
    sprawozdanie: Sprawozdanie,
    kurs_eur: Decimal | None,
) -> OcenaJednostki:
    """Status i badanie jednostki z rejestru reguł. Dla roku poprzedniego bierze
    wielkości z kolumny roku poprzedniego sprawozdania, a zatrudnienie z jego okresu."""
    if kurs_eur is not None and kurs_eur <= 0:
        raise NieprawidloweDaneError(
            f"Kurs euro {kurs_eur} nie może być zerowy ani ujemny: progi w złotych wyszłyby zerowe albo ujemne "
            "i ocena badania byłaby fałszywa. Podaj kurs NBP z dnia bilansowego roku poprzedniego.",
            kod="ksiegi.kurs_nieprawidlowy",
        )
    # Progi wielkości i badania są progami roku obrotowego, który się zaczyna (art. 14 ust. 2-3 ustawy
    # z 6.12.2024, DU/2024/1863), a nie roku, który się kończy.
    na_dzien = okres.data_od
    mikro = ksiegi_sprawozdanie.Progi(
        aktywa=rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_AKTYWA_ZL, na_dzien),
        przychody=rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_PRZYCHODY_ZL, na_dzien),
        zatrudnienie=rejestr_regul.wartosc(rejestr_regul.UOR_MIKRO_ZATRUDNIENIE, na_dzien),
    )
    mala = ksiegi_sprawozdanie.Progi(
        aktywa=rejestr_regul.wartosc(rejestr_regul.UOR_MALA_AKTYWA_ZL, na_dzien),
        przychody=rejestr_regul.wartosc(rejestr_regul.UOR_MALA_PRZYCHODY_ZL, na_dzien),
        zatrudnienie=rejestr_regul.wartosc(rejestr_regul.UOR_MALA_ZATRUDNIENIE, na_dzien),
    )
    biezacy, zrodlo = _dane_roku(conn, okres, sprawozdanie, poprzedni=False)

    poprzedni: DaneProgow | None = None
    zrodlo_poprzedni: str | None = None
    obowiazek: bool | None = False
    pozycje: list[str] = []
    if sprawozdanie.okres_poprzedni is not None:
        poprzedni, zrodlo_poprzedni = _dane_roku(
            conn, sprawozdanie.okres_poprzedni, sprawozdanie, poprzedni=True
        )
        if kurs_eur is None:
            obowiazek = None
            pozycje.append(
                "badanie: brak kursu NBP z dnia bilansowego roku poprzedniego "
                "(art. 3 ust. 2 ustawy o rachunkowości), progi w euro nie da się przeliczyć"
            )
        else:
            # Progi art. 64 ust. 1 pkt 4 lit. b i c to euro razy kurs, do grosza. Ustawa nie zaokrągla ich
            # do tysięcy złotych (art. 3 ust. 2): przy kursie 4,3000 zaokrąglenie podniosłoby próg aktywów
            # z 13 437 500 zł do 13 438 000 zł.
            badanie = ksiegi_sprawozdanie.Progi(
                aktywa=przelicz_na_zlote(
                    rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_AKTYWA_EURO, na_dzien), kurs_eur
                ),
                przychody=przelicz_na_zlote(
                    rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_PRZYCHODY_EURO, na_dzien), kurs_eur
                ),
                zatrudnienie=rejestr_regul.wartosc(rejestr_regul.UOR_BADANIE_ZATRUDNIENIE, na_dzien),
            )
            obowiazek = ksiegi_sprawozdanie.obowiazek_badania(poprzedni, badanie)
    lata, status_pierwszego = _lata_statusu(
        conn,
        okres=okres,
        sprawozdanie=sprawozdanie,
        biezacy=biezacy,
        poprzedni=poprzedni,
        poczatek=_poczatek_dzialalnosci(cfg, conn),
    )
    kategoria: str
    if lata is None:
        kategoria = "nieustalona"
        pozycje.append(
            "status jednostki: księgi nie mają wszystkich lat od początku działalności, a status roku "
            "poprzedniego nie został podany. Podaj go (`ksiegi status-roku`), z datą i osobą."
        )
    else:
        kategoria = ksiegi_sprawozdanie.kategoria_jednostki(
            lata, mikro=mikro, mala=mala, status_pierwszego=status_pierwszego
        )
    return OcenaJednostki(
        kategoria=kategoria,
        pewnie_co_najmniej_mala=ksiegi_sprawozdanie.pewnie_co_najmniej_mala(biezacy, poprzedni, mala=mala),
        biezacy=biezacy,
        zrodlo_zatrudnienia=zrodlo,
        poprzedni=poprzedni,
        zrodlo_zatrudnienia_poprzedniego=zrodlo_poprzedni,
        obowiazek_badania=obowiazek,
        pozycje=tuple(pozycje),
    )


def progi_jednostki(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    okres_id: int,
    kurs_eur: Decimal | None = None,
) -> OcenaJednostki:
    """Kategoria jednostki (mikro, mała, inna) i obowiązek badania przed zatwierdzeniem.

    `kurs_eur` to kurs NBP z dnia bilansowego roku poprzedniego, wpisany przez
    człowieka. Bez niego badanie da się ocenić tylko dla okresu bez roku poprzedniego."""
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=okres, na_dzien=None)
    _wymagaj_roku_poprzedniego(cfg, conn, spr)
    ocena = _ocena(cfg, conn, okres=okres, sprawozdanie=spr, kurs_eur=kurs_eur)
    pozycje = list(ocena.pozycje)
    podpis = conn.execute(
        "SELECT dzialalnosc_data, badanie_firma, zarzad_jednoosobowy FROM sprawozdanie_podpis "
        "WHERE okres_id = ?",
        (okres.id,),
    ).fetchone()
    if podpis is None:
        pozycje.append("podpis sprawozdania: brak osoby i daty podpisu (art. 52 ust. 2 ustawy o rachunkowości)")
    elif podpis[2] is None:
        pozycje.append(
            "zarząd: nie wpisano, czy jest jednoosobowy (art. 52 ust. 2b ustawy o rachunkowości)"
        )
    elif podpis[2] == 0 and not _czlonkowie_zarzadu(conn, okres.id):
        pozycje.append(
            "zarząd wieloosobowy: brak oświadczeń albo odmów pozostałych członków "
            "(art. 52 ust. 2b ustawy o rachunkowości)"
        )
    if ocena.kategoria == "inna" and (podpis is None or podpis[0] is None):
        pozycje.append(
            "sprawozdanie z działalności: brak daty sporządzenia (art. 49 ust. 1 ustawy o rachunkowości)"
        )
    if ocena.obowiazek_badania and (podpis is None or podpis[1] is None):
        pozycje.append(
            "badanie przed zatwierdzeniem: brak firmy audytorskiej i umowy "
            "(art. 53 ust. 1a, art. 64 ust. 1 pkt 4 ustawy o rachunkowości)"
        )
    return OcenaJednostki(
        kategoria=ocena.kategoria,
        pewnie_co_najmniej_mala=ocena.pewnie_co_najmniej_mala,
        biezacy=ocena.biezacy,
        zrodlo_zatrudnienia=ocena.zrodlo_zatrudnienia,
        poprzedni=ocena.poprzedni,
        zrodlo_zatrudnienia_poprzedniego=ocena.zrodlo_zatrudnienia_poprzedniego,
        obowiazek_badania=ocena.obowiazek_badania,
        pozycje=tuple(pozycje),
    )


def zapisz_zatrudnienie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    zatrudnienie: Decimal,
    oswiadczyl: str,
    dzien: date,
) -> None:
    """Oświadczenie kierownika o średniorocznym zatrudnieniu w etatach. Używane,
    gdy kartoteka płac nie ma umów o pracę w okresie."""
    if zatrudnienie < 0:
        raise NieprawidloweDaneError("Zatrudnienie w etatach nie może być ujemne.", kod="ksiegi.zatrudnienie")
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    with operacja(conn, kontekst):
        conn.execute(
            "INSERT INTO sprawozdanie_zatrudnienie "
            "(okres_id, zatrudnienie, oswiadczyl, oswiadczenie_data) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(okres_id) DO UPDATE SET zatrudnienie = excluded.zatrudnienie, "
            "oswiadczyl = excluded.oswiadczyl, oswiadczenie_data = excluded.oswiadczenie_data",
            (okres.id, str(zatrudnienie), oswiadczyl, dzien.isoformat()),
        )


def ustaw_status_roku_poprzedniego(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    kategoria: str,
    osoba: str,
    dzien: date,
) -> None:
    """Status jednostki w roku poprzedzającym okres, podany przez człowieka, gdy księgi nie mają wszystkich lat od
    początku działalności (art. 3 ust. 1 pkt 1a i 1b ustawy o rachunkowości). Bez wartości domyślnej: `kategoria`
    to dokładnie `mikro`, `mala` albo `inna`. Wpis zostaje z datą i osobą, a zmiana zostawia ślad w dzienniku."""
    if kategoria not in ("mikro", "mala", "inna"):
        raise NieprawidloweDaneError(
            f"Status jednostki {kategoria!r}: wpisz mikro, mala albo inna.", kod="ksiegi.status_roku_kategoria"
        )
    if not osoba.strip():
        raise NieprawidloweDaneError(
            "Podaj osobę, która ustaliła status roku poprzedniego.", kod="ksiegi.status_roku_osoba"
        )
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    if okres.status == "zamkniety":
        raise KsiegiError(
            f"Okres „{okres.nazwa}” jest zamknięty, a status roku poprzedniego wchodzi do sprawozdania tego "
            "okresu. Zmiana zamkniętego sprawozdania nie jest możliwa.",
            kod="ksiegi.status_roku_zamkniety",
        )
    if ksiegi_model.okres_dla_daty(conn, okres.data_od - timedelta(days=1)) is None:
        raise KsiegiError(
            f"Okres „{okres.nazwa}” nie ma roku poprzedniego w księgach, więc jego status nie ma czego oprzeć. "
            "Status rozpoczęcia działalności liczy się z roku, w którym spółka zaczynała.",
            kod="ksiegi.status_roku_brak_roku",
        )
    przed = _status_roku_poprzedniego(conn, okres.id)
    with operacja(conn, kontekst):
        conn.execute(
            "INSERT INTO status_poprzedniego_roku (okres_id, kategoria, osoba, dzien) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(okres_id) DO UPDATE SET kategoria = excluded.kategoria, osoba = excluded.osoba, "
            "dzien = excluded.dzien",
            (okres.id, kategoria, osoba.strip(), dzien.isoformat()),
        )
        core_dziennik.zapisz(
            conn,
            operacja="status_roku_poprzedniego",
            encja="status_poprzedniego_roku",
            encja_id=okres.id,
            dane_przed={"kategoria": przed},
            dane_po={"kategoria": kategoria, "osoba": osoba.strip(), "dzien": dzien.isoformat()},
        )


@dataclass(frozen=True)
class CzlonekZarzadu:
    """Pozostały członek zarządu z ooświadczeniem o spełnieniu wymagań albo z odmową
    (art. 52 ust. 2b ustawy o rachunkowości). Wartość `oswiadczenie` to `oswiadczenie` albo `odmowa`."""

    nazwisko: str
    oswiadczenie: str


_OSWIADCZENIA_CZLONKOW: tuple[str, ...] = ("oswiadczenie", "odmowa")


def czlonek_zarzadu_z_wpisu(wpis: str) -> CzlonekZarzadu:
    """`NAZWISKO:oswiadczenie` albo `NAZWISKO:odmowa`. Dwukropek jest ostatni, bo nazwisko go nie ma."""
    nazwisko, dwukropek, oswiadczenie = wpis.rpartition(":")
    if not dwukropek or not nazwisko.strip():
        raise NieprawidloweDaneError(
            f"Członek zarządu {wpis.strip()!r}: wpisz „NAZWISKO:oswiadczenie” albo „NAZWISKO:odmowa”.",
            kod="ksiegi.czlonek_format",
        )
    return CzlonekZarzadu(nazwisko=nazwisko.strip(), oswiadczenie=oswiadczenie.strip())


def _czlonkowie_zarzadu(conn: sqlite3.Connection, okres_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT nazwisko, oswiadczenie FROM sprawozdanie_czlonek_zarzadu WHERE okres_id = ?",
        (okres_id,),
    ).fetchall()


def zapisz_podpis_i_badanie(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    okres_id: int,
    podpisal: str,
    data_podpisu: date,
    dzialalnosc_data: date | None = None,
    badanie_firma: str | None = None,
    badanie_umowa_data: date | None = None,
    zarzad_jednoosobowy: bool | None = None,
    czlonkowie: tuple[CzlonekZarzadu, ...] = (),
) -> None:
    """Fakty po stronie człowieka: kto podpisał sprawozdanie i kiedy (art. 52 ust. 2),
    kiedy sporządzono sprawozdanie z działalności (art. 49 ust. 1), z którą firmą
    audytorską i kiedy zawarto umowę o badanie (art. 53 ust. 1a) oraz jaką wielkość ma
    zarząd (art. 52 ust. 2b).

    Każde wywołanie zapisuje cały stan podpisu: pozostali członkowie zarządu z poprzedniego
    wpisu znikają, a brak wartości w `zarzad_jednoosobowy` oznacza, że człowiek jej nie podał.
    Zarząd wieloosobowy wpisuje się przez `czlonkowie`, zarząd jednoosobowy przez
    `zarzad_jednoosobowy=True`; obu naraz nie da się."""
    if (badanie_firma is None) != (badanie_umowa_data is None):
        raise NieprawidloweDaneError(
            "Firma audytorska i data umowy o badanie idą razem: podaj obie albo żadnej.",
            kod="ksiegi.badanie_niepelne",
        )
    if zarzad_jednoosobowy and czlonkowie:
        raise NieprawidloweDaneError(
            "Zarząd jednoosobowy nie ma pozostałych członków. Podaj albo zarząd jednoosobowy, "
            "albo członków z oświadczeniem lub odmową.",
            kod="ksiegi.zarzad_sprzeczny",
        )
    nazwiska = [czlonek.nazwisko.strip() for czlonek in czlonkowie]
    if any(not nazwisko for nazwisko in nazwiska):
        raise NieprawidloweDaneError(
            "Członek zarządu bez nazwiska.", kod="ksiegi.czlonek_bez_nazwiska"
        )
    if len(set(nazwiska)) != len(nazwiska):
        raise NieprawidloweDaneError(
            "Ten sam członek zarządu jest wpisany dwa razy.", kod="ksiegi.czlonek_powtorzony"
        )
    for czlonek in czlonkowie:
        if czlonek.oswiadczenie not in _OSWIADCZENIA_CZLONKOW:
            raise NieprawidloweDaneError(
                f"Członek {czlonek.nazwisko!r}: oczekiwano oswiadczenie albo odmowa, "
                f"podano {czlonek.oswiadczenie!r}.",
                kod="ksiegi.czlonek_oswiadczenie",
            )
    # Obecność członków sama mówi, że zarząd jest wieloosobowy.
    zarzad: int | None = 0 if czlonkowie else (None if zarzad_jednoosobowy is None else int(zarzad_jednoosobowy))
    okres = ksiegi_model.okres_po_id(conn, okres_id)
    # Podpis składa się po dniu bilansowym: sprawozdanie za rok kończący się danego dnia nie może
    # być podpisane tego dnia ani wcześniej, bo zapisy tego dnia mogą jeszcze wpłynąć.
    if data_podpisu <= okres.data_do:
        raise NieprawidloweDaneError(
            f"Data podpisu {data_podpisu.isoformat()} nie jest późniejsza niż dzień bilansowy "
            f"okresu „{okres.nazwa}” ({okres.data_do.isoformat()}). Podpis składa się po tym dniu; "
            "popraw datę, bo trafi do e-Sprawozdania jako data sporządzenia.",
            kod="ksiegi.podpis_przed_bilansem",
        )
    # Podpis i członkowie zarządu (UPSERT, DELETE, INSERT) idą w jednej transakcji: awaria między
    # krokami nie zostawia podpisu nadpisanego przy zgubionych członkach.
    with operacja(conn, kontekst), transakcja(conn):
        conn.execute(
            "INSERT INTO sprawozdanie_podpis "
            "(okres_id, podpisal, data_podpisu, dzialalnosc_data, badanie_firma, badanie_umowa_data, "
            "zarzad_jednoosobowy) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(okres_id) DO UPDATE SET podpisal = excluded.podpisal, "
            "data_podpisu = excluded.data_podpisu, dzialalnosc_data = excluded.dzialalnosc_data, "
            "badanie_firma = excluded.badanie_firma, badanie_umowa_data = excluded.badanie_umowa_data, "
            "zarzad_jednoosobowy = excluded.zarzad_jednoosobowy",
            (
                okres.id,
                podpisal,
                data_podpisu.isoformat(),
                None if dzialalnosc_data is None else dzialalnosc_data.isoformat(),
                badanie_firma,
                None if badanie_umowa_data is None else badanie_umowa_data.isoformat(),
                zarzad,
            ),
        )
        conn.execute("DELETE FROM sprawozdanie_czlonek_zarzadu WHERE okres_id = ?", (okres.id,))
        conn.executemany(
            "INSERT INTO sprawozdanie_czlonek_zarzadu (okres_id, nazwisko, oswiadczenie) VALUES (?, ?, ?)",
            [(okres.id, nazwisko, czlonek.oswiadczenie) for nazwisko, czlonek in zip(nazwiska, czlonkowie)],
        )

_ODPOWIEDZI_TAK_NIE = ("tak", "nie")


@dataclass(frozen=True)
class TekstySprawozdania:
    """Teksty roku, których e-Sprawozdanie wymaga, a program nie wyprowadza z ksiąg.
    `None` w polu to brak wpisu; brak wiersza roku to same `None`."""

    rok: int
    uproszczenia: str | None
    kontynuacja: str | None
    zagrozenie: str | None
    zagrozenie_opis: str | None
    informacja_dodatkowa: str | None

    def brakujace(self) -> list[str]:
        """Pola do uzupełnienia przed eksportem, w kolejności formularza."""
        brak: list[str] = []
        if self.uproszczenia is None:
            brak.append("uproszczenia (P_4)")
        if self.kontynuacja is None:
            brak.append("kontynuacja działalności (P_5A)")
        if self.zagrozenie is None:
            brak.append("zagrożenie kontynuacji (P_5B)")
        elif self.zagrozenie == "tak" and self.zagrozenie_opis is None:
            brak.append("opis zagrożenia (P_5C)")
        if self.informacja_dodatkowa is None:
            brak.append("informacja dodatkowa")
        return brak


def zapisz_teksty_sprawozdania(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    rok: int,
    uproszczenia: str,
    kontynuacja: str,
    zagrozenie: str,
    zagrozenie_opis: str,
    informacja_dodatkowa: str,
) -> None:
    """Zapisuje cały zestaw tekstów roku. Tekst wpisuje człowiek: pusty tekst to odmowa,
    a nie wpis pusty. `kontynuacja` i `zagrozenie` to „tak” albo „nie”; opis okoliczności
    podaje się tylko przy zagrożeniu „tak”, bo inaczej dane byłyby sprzeczne."""

    def tekst(wartosc: str, pole: str) -> str:
        oczyszczony = wartosc.strip()
        if not oczyszczony:
            raise NieprawidloweDaneError(
                f"Pole „{pole}” jest puste. Ten tekst wpisuje człowiek; program go nie uzupełnia.",
                kod="ksiegi.teksty_puste",
            )
        return oczyszczony

    for wartosc, pole in ((kontynuacja, "kontynuacja"), (zagrozenie, "zagrożenie")):
        if wartosc not in _ODPOWIEDZI_TAK_NIE:
            raise NieprawidloweDaneError(
                f"Pole „{pole}” przyjmuje tylko „tak” albo „nie”, podano {wartosc!r}.",
                kod="ksiegi.teksty_tak_nie",
            )
    opis = zagrozenie_opis.strip()
    if zagrozenie == "tak" and not opis:
        raise NieprawidloweDaneError(
            "Zagrożenie kontynuacji „tak” wymaga opisu okoliczności (P_5C).",
            kod="ksiegi.teksty_zagrozenie_bez_opisu",
        )
    if zagrozenie == "nie" and opis:
        raise NieprawidloweDaneError(
            "Opis okoliczności podaje się tylko przy zagrożeniu „tak”.",
            kod="ksiegi.teksty_opis_bez_zagrozenia",
        )
    with operacja(conn, kontekst):
        conn.execute(
            "INSERT INTO sprawozdanie_teksty "
            "(rok, uproszczenia, kontynuacja, zagrozenie, zagrozenie_opis, informacja_dodatkowa) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(rok) DO UPDATE SET uproszczenia = excluded.uproszczenia, "
            "kontynuacja = excluded.kontynuacja, zagrozenie = excluded.zagrozenie, "
            "zagrozenie_opis = excluded.zagrozenie_opis, "
            "informacja_dodatkowa = excluded.informacja_dodatkowa",
            (
                rok,
                tekst(uproszczenia, "uproszczenia"),
                kontynuacja,
                zagrozenie,
                opis if zagrozenie == "tak" else None,
                tekst(informacja_dodatkowa, "informacja dodatkowa"),
            ),
        )


def teksty_sprawozdania(conn: sqlite3.Connection, *, rok: int) -> TekstySprawozdania:
    """Teksty roku. Brak wiersza to pusty zestaw, nie błąd. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT uproszczenia, kontynuacja, zagrozenie, zagrozenie_opis, informacja_dodatkowa "
        "FROM sprawozdanie_teksty WHERE rok = ?",
        (rok,),
    ).fetchone()
    if wiersz is None:
        return TekstySprawozdania(rok, None, None, None, None, None)
    return TekstySprawozdania(rok, wiersz[0], wiersz[1], wiersz[2], wiersz[3], wiersz[4])


def pola_tekstow(conn: sqlite3.Connection, *, rok: int) -> dict[str, str]:
    """Teksty roku pod nazwami pól `zapisz_teksty_sprawozdania`; bez zapisu pusty słownik."""
    teksty = teksty_sprawozdania(conn, rok=rok)
    if teksty.uproszczenia is None:
        return {}
    return {
        "uproszczenia": teksty.uproszczenia,
        "kontynuacja": teksty.kontynuacja or "",
        "zagrozenie": teksty.zagrozenie or "",
        "zagrozenie_opis": teksty.zagrozenie_opis or "",
        "informacja_dodatkowa": teksty.informacja_dodatkowa or "",
    }


def pola_podpisu(conn: sqlite3.Connection, *, okres_id: int) -> dict[str, str]:
    """Zapisany podpis okresu jako napisy formularza; bez zapisu pusty słownik."""
    wiersz = conn.execute(
        "SELECT podpisal, data_podpisu, dzialalnosc_data, badanie_firma, badanie_umowa_data, zarzad_jednoosobowy "
        "FROM sprawozdanie_podpis WHERE okres_id = ?",
        (okres_id,),
    ).fetchone()
    if wiersz is None:
        return {}
    return {
        "podpisal": wiersz[0],
        "dzien": wiersz[1],
        "dzialalnosc_dzien": wiersz[2] or "",
        "badanie_firma": wiersz[3] or "",
        "badanie_umowa_dzien": wiersz[4] or "",
        "zarzad": "" if wiersz[5] is None else ("jednoosobowy" if wiersz[5] else "wieloosobowy"),
        "czlonkowie_tekst": "\n".join(f"{c[0]}: {c[1]}" for c in _czlonkowie_zarzadu(conn, okres_id)),
    }


_WARIANT_RZIS_OPIS = {"porownawczy": "porównawczym", "kalkulacyjny": "kalkulacyjnym"}
_AMORTYZACJA_OPIS = {
    "rowna_podatkowej": "amortyzacja bilansowa równa podatkowej",
    "wlasna": "amortyzacja bilansowa własna, odmienna od podatkowej",
}
_LEASING_OPIS = {
    "podatkowy": "leasing ujmowany według zasad podatkowych",
    "bilansowy": "leasing ujmowany według zasad bilansowych",
}


def _zasady_z_polityki(
    polityka: ksiegi_polityka.PolitykaRachunkowosci,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """P_6A, P_6B i P_6C wzoru z pól obowiązującej polityki: wycena, wynik, sposób
    sporządzenia. Tekst wynika wprost z wyborów zapisanych w polityce, bez własnych
    sformułowań o zasadach, których program nie stosuje."""
    wycena = (
        f"{_AMORTYZACJA_OPIS[polityka.amortyzacja_bilansowa]}; "
        f"{_LEASING_OPIS[polityka.leasing]}; "
        f"próg istotności rozliczeń międzyokresowych {polityka.prog_istotnosci_rmk} zł.",
    )
    wynik = (
        f"wynik finansowy ustalany przy rachunku zysków i strat w wariancie "
        f"{_WARIANT_RZIS_OPIS[polityka.wariant_rzis]}.",
    )
    sporzadzenie = (
        "sprawozdanie sporządzone w złotych z ksiąg prowadzonych metodą podwójnego zapisu, "
        f"zgodnie z uchwałą {polityka.uchwala_oznaczenie} z dnia {polityka.uchwala_data.isoformat()}.",
    )
    return wycena, wynik, sporzadzenie


@dataclass(frozen=True)
class WynikSprawozdaniaXml:
    rodzaj: str
    rok: int
    wzor: str
    sciezka: Path


def wskazowka_zlozenia(wynik: WynikSprawozdaniaXml, krs: str) -> str:
    """Polecenie, którym odnotowuje się złożenie pliku w portalu (kanał „inny”).

    E-Sprawozdanie nie wraca z portalu z numerem, który dałby się wpisać jako
    `--identyfikator`, więc identyfikatorem podmiotu w uwagach jest KRS."""
    return (
        f"python -m eliczydlo zlozenia dodaj --kanal inny "
        f"--rodzaj 'e-Sprawozdanie {wynik.wzor} za {wynik.rok}' "
        f"--zlozono RRRR-MM-DD --okres {wynik.rok} --uwagi 'KRS {krs}'"
    )


def sprawozdanie_xml(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    rok: int,
    kontekst: Kontekst,
    kurs_eur: Decimal | None = None,
) -> WynikSprawozdaniaXml:
    """e-Sprawozdanie roku w XML wzoru MF: SFJMAZ(2) dla zal. 5, SFJMIZ(2) dla zal. 4.

    Odmawia z komunikatem, gdy brakuje czegokolwiek, co wzór wymaga: roków obrotowych,
    zgodności ksiąg, kategorii jednostki, kursu do obowiązku badania, daty podpisu,
    tekstów roku, adresu siedziby. Plik zapisuje się dopiero po przejściu XSD.
    Wynik trafia do `dane/eksport/`, z wpisem w dzienniku zdarzeń."""
    dzien_konca = date(rok, 12, 31)
    okres = ksiegi_model.okres_dla_daty(conn, dzien_konca)
    if okres is None or okres.data_do != dzien_konca:
        raise KsiegiError(
            f"e-Sprawozdanie obejmuje rok obrotowy kończący się 31.12.{rok}, a taki okres nie "
            "istnieje. Otwórz okres (`ksiegi okres otworz`).",
            kod="ksiegi.brak_okresu_roku",
        )
    # Sprawozdanie sporządza się na dzień bilansowy, który już nastąpił (art. 52 ust. 1 ustawy o rachunkowości).
    # Rok, który trwa, ma księgi do bieżącego dnia, nie sprawozdanie: ten sam plik za niedokonczony rok byłby zgadywaniem.
    if _dzis() <= okres.data_do:
        raise KsiegiError(
            f"Rok obrotowy „{okres.nazwa}” kończy się {okres.data_do.strftime('%d.%m.%Y')}, a e-Sprawozdanie "
            "sporządza się po dniu bilansowym. Bieżący rok ma bilans próbny (ekran sprawozdania, "
            "`ksiegi sprawozdanie`), nie e-Sprawozdanie.",
            kod="ksiegi.xml_rok_niezakonczony",
        )
    spr = ksiegi_sprawozdanie.sporzadz(conn, okres=okres, na_dzien=None)
    _wymagaj_roku_poprzedniego(cfg, conn, spr)
    spr.sprawdz()
    ocena = _ocena(cfg, conn, okres=okres, sprawozdanie=spr, kurs_eur=kurs_eur)
    # Odmowa przy niepewnej małej to zawsze. Niepewna jest też mikro, gdy mała jest pewna: wtedy
    # zał. 5 (dla mikro i małej) powstaje, a zał. 4 (dla mikro) nie ma pewnej podstawy i odmawia.
    if ocena.kategoria == "nieustalona" and not ocena.pewnie_co_najmniej_mala:
        raise KsiegiError(
            "Nie da się ustalić, czy jednostka jest mikro czy mała: księgi nie mają wszystkich lat od początku "
            "działalności, a status roku poprzedniego nie został podany. Podaj go (`ksiegi status-roku`). "
            "Program nie zgaduje, więc e-Sprawozdania XML nie zapisuje.",
            kod="ksiegi.xml_status_nieustalony",
        )
    if ocena.kategoria == "nieustalona" and spr.zalacznik == "4":
        raise KsiegiError(
            "Polityka wskazuje załącznik nr 4 (jednostka mikro), a nie da się ustalić, czy jednostka jest mikro: "
            "mała jest pewna, mikro nie. Program nie zgaduje, więc e-Sprawozdania XML nie zapisuje.",
            kod="ksiegi.xml_status_nieustalony",
        )
    if ocena.kategoria == "inna":
        raise KsiegiError(
            "Jednostka ponad progami małej nie składa e-Sprawozdania w zał. 4 ani 5. "
            "Wzór dla jednostek średnich i dużych jest poza zakresem programu.",
            kod="ksiegi.xml_ponad_progi",
        )
    if spr.zalacznik == "4":
        if ocena.kategoria != "mikro":
            raise KsiegiError(
                "Polityka wskazuje załącznik nr 4 (jednostka mikro), a według progów jednostka "
                "jest mała. Zmień załącznik w polityce na nr 5.",
                kod="ksiegi.xml_zalacznik_nie_pasuje",
            )
        rodzaj = "mikro"
    else:
        rodzaj = "mala"
    if ocena.obowiazek_badania is None:
        raise KsiegiError(
            "Brak kursu NBP z dnia bilansowego roku poprzedniego, więc nie wiadomo, czy jest obowiązek "
            "badania. Podaj kurs (--kurs-eur); program nie zgaduje kursu.",
            kod="ksiegi.xml_brak_kursu",
        )
    if cfg.forma_prawna != "sp_zoo":
        raise KsiegiError(
            "e-Sprawozdanie w tym wzorze dotyczy spółki z o.o.; [firma] forma_prawna to "
            f"{cfg.forma_prawna!r}.",
            kod="ksiegi.xml_forma_nie_spolka",
        )
    podpis = conn.execute(
        "SELECT data_podpisu FROM sprawozdanie_podpis WHERE okres_id = ?", (okres.id,)
    ).fetchone()
    if podpis is None:
        raise KsiegiError(
            "Brak podpisu sprawozdania (art. 52 ust. 2 ustawy o rachunkowości). Wpisz go poleceniem "
            "`ksiegi podpis`.",
            kod="ksiegi.xml_brak_podpisu",
        )
    data_podpisu = date.fromisoformat(str(podpis[0]))
    nowszy = conn.execute(
        "SELECT d.id, d.rodzaj, nr_d.nr "
        "FROM dekret AS d "
        f"{ksiegi_model.nr_w_dzienniku_join('d')} "
        "WHERE d.okres_id = ? AND d.status <> 'roboczy' "
        "AND date(d.zatwierdzono_ts, 'localtime') > ? "
        "AND d.id NOT IN (SELECT dekret_wyniku_id FROM zamkniecie_okresu WHERE dekret_wyniku_id IS NOT NULL) "
        "ORDER BY d.id LIMIT 1",
        (okres.id, data_podpisu.isoformat()),
    ).fetchone()
    if nowszy is not None:
        id_dekretu, rodzaj_dekretu, nr = nowszy
        # Bilans otwarcia nie wchodzi do numeracji dziennika (nr NULL), więc wskazuje się go po ID.
        opis = "Bilans otwarcia" if rodzaj_dekretu == "bilans_otwarcia" else f"Dekret nr {nr}"
        raise KsiegiError(
            f"{opis} (ID {id_dekretu}) zatwierdzono po dacie podpisu sprawozdania "
            f"({data_podpisu.strftime('%d.%m.%Y')}). "
            "Plik miałby datę sporządzenia starszą niż zapisy, które zawiera. Wpisz podpis ponownie (`ksiegi podpis`).",
            kod="ksiegi.xml_podpis_nieaktualny",
        )
    teksty = teksty_sprawozdania(conn, rok=rok)
    brak = teksty.brakujace()
    if brak:
        raise KsiegiError(
            "Brak tekstów e-Sprawozdania: " + "; ".join(brak) + ". Wpisz je poleceniem "
            "`ksiegi sprawozdanie tekst` (okno i strona mają te same pola).",
            kod="ksiegi.xml_brak_tekstow",
        )
    polityka = ksiegi_polityka.obowiazujaca(conn, okres.data_do)
    zasady_wycena, zasady_wynik, zasady_sporzadzenie = _zasady_z_polityki(polityka)
    # Odmowa o brakujących kluczach `[firma] siedziba_*` wychodzi z `firma_siedziba`.
    siedziba = cfg.firma_siedziba
    adres = ksiegi_sprawozdanie_xml.AdresSiedziby(
        wojewodztwo=str(siedziba["wojewodztwo"]),
        powiat=str(siedziba["powiat"]),
        gmina=str(siedziba["gmina"]),
        miejscowosc=str(siedziba["miejscowosc"]),
        kod_pocztowy=str(siedziba["kod_pocztowy"]),
        nr_domu=str(siedziba["nr_domu"]),
        ulica=siedziba["ulica"],
        nr_lokalu=siedziba["nr_lokalu"],
    )
    podmiot = ksiegi_sprawozdanie_xml.Podmiot(
        nazwa=cfg.firma_nazwa, nip=cfg.firma_nip, krs=cfg.spolka_krs, adres=adres
    )
    naglowek = ksiegi_sprawozdanie_xml.Naglowek(
        okres_od=okres.data_od,
        okres_do=okres.data_do,
        data_sporzadzenia=data_podpisu,
        zatrudnienie=ocena.biezacy.zatrudnienie,
        badanie=bool(ocena.obowiazek_badania),
    )
    teksty_xml = ksiegi_sprawozdanie_xml.Teksty(
        uproszczenia=str(teksty.uproszczenia),
        kontynuacja=teksty.kontynuacja == "tak",
        zagrozenie=teksty.zagrozenie == "tak",
        zagrozenie_opis=teksty.zagrozenie_opis,
        informacja_dodatkowa=str(teksty.informacja_dodatkowa),
        zasady_wycena=zasady_wycena,
        zasady_wynik=zasady_wynik,
        zasady_sporzadzenie=zasady_sporzadzenie,
    )
    bajty = ksiegi_sprawozdanie_xml.zbuduj(
        rodzaj,
        spr,
        podmiot=podmiot,
        naglowek=naglowek,
        teksty=teksty_xml,
        katalog_xsd=cfg.sciezka("xsd"),
    )
    sciezka = cfg.sciezka("eksport") / ksiegi_sprawozdanie_xml.nazwa_pliku(rodzaj, rok)
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(stan.st_mtime, tz=timezone.utc).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="sprawozdanie_xml",
                encja="sprawozdanie",
                sciezka=sciezka,
                bajty=bajty,
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "rodzaj": rodzaj,
                    "rok": rok,
                    "nadpisanie": poprzedni is not None,
                },
            )
    wzor = "SFJMAZ(2)" if rodzaj == "mala" else "SFJMIZ(2)"
    return WynikSprawozdaniaXml(rodzaj=rodzaj, rok=rok, wzor=wzor, sciezka=sciezka)


def eksportuj_sprawozdanie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    sprawozdanie: Sprawozdanie,
    *,
    kontekst: Kontekst,
) -> Path:
    """Wydruk sprawozdania do `20_BIEZACE/{rok}/sprawozdanie/`, ze
    śladem w dzienniku zdarzeń.

    `20_BIEZACE/`, a nie `dane/eksport/`, i to jest rozstrzygnięcie, nie
    przyzwyczajenie: `dane/eksport/` trzyma zrzuty robocze, którymi
    sprawdza się stan ksiąg, a `20_BIEZACE/` — dokumenty roku, obok
    JPK i deklaracji (`jpk/pkpir.py`, `jpk/st.py`, `jpk/v7m.py`
    zapisują tam tym samym wzorcem). Bilans i rachunek zysków i strat
    należą do tej drugiej rodziny: są dokumentem sprawozdawczym roku, a
    nie zrzutem na potrzeby jednej kontroli.

    Rok bierze się z DNIA sprawozdania, nie z nazwy okresu: nazwa jest
    etykietą dla człowieka („14.07.2026–31.12.2027”) i nie musi być
    rokiem.

    Dlaczego `conn` i `kontekst`, skoro sam CSV liczy się bez bazy:
    plik idzie w tryb `"w"`, czyli MILCZĄCO NADPISUJE poprzedni wydruk
    tego samego okresu. Bilans wydrukowany po raz drugi po dołożeniu
    dekretów jest INNYM dokumentem niż pierwszy, a bez wpisu w
    `dziennik_zdarzen` nie zostawał po tym żaden ślad — na pytanie
    „skąd wziął się plik w 20_BIEZACE i czy to ta wersja, którą
    wysłano” program nie miał czym odpowiedzieć. Nadpisanie jest
    odnotowane w `dane_przed` (rozmiar i czas poprzedniego pliku),
    wynik w `dane_po`.

    Zapis pliku idzie przez `core.plik_wyniku.zapisz_wpis_z_plikiem`: wpis i bajty w jednej transakcji, plik po commicie."""
    _wymagaj_roku_poprzedniego(cfg, conn, sprawozdanie)
    katalog = cfg.sciezka("biezace") / str(sprawozdanie.na_dzien.year) / "sprawozdanie"
    sciezka = katalog / ksiegi_eksport.nazwa_pliku_sprawozdania(sprawozdanie)
    with operacja(conn, kontekst):
        poprzedni: dict[str, object] | None = None
        if sciezka.exists():
            stan = sciezka.stat()
            poprzedni = {
                "sciezka": str(sciezka),
                "rozmiar_bajtow": stan.st_size,
                "zmodyfikowany": datetime.fromtimestamp(
                    stan.st_mtime, tz=timezone.utc
                ).isoformat(),
            }
        with transakcja(conn):
            zapisz_wpis_z_plikiem(
                conn,
                operacja="sprawozdanie_eksport",
                encja="sprawozdanie",
                sciezka=sciezka,
                bajty=ksiegi_eksport.sprawozdanie_csv(sprawozdanie),
                dane_przed=poprzedni,
                dane_po={
                    "sciezka": str(sciezka),
                    "na_dzien": sprawozdanie.na_dzien.isoformat(),
                    "zgadza_sie": sprawozdanie.zgadza_sie,
                    "nadpisanie": poprzedni is not None,
                },
            )
    return sciezka

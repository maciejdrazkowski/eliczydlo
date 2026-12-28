"""Kolejka zadań sieciowych.

Strona nie ma sieci, więc operację sieciową tylko ZLECA
(`zlec`), a wykonuje ją proces workera (`eliczydlo.worker`): bierze
zadanie (`pobierz_nastepne`), woła ten sam adapter co wiersz poleceń i
zapisuje wynik (`zakoncz`). Ekran odpytuje `stan` do stanu końcowego.

Każda zmiana wiersza idzie przez ten moduł (reguła 1) w `transakcja`,
czyli w `BEGIN IMMEDIATE`: dwóch workerów nie weźmie tego samego zadania,
a dwa POST-y z tym samym tokenem nie założą dwóch wierszy.

Zadanie porzucone (`w_toku` dłużej niż limit, bo worker padł) wraca jako
`blad` z opisem, NIGDY do `oczekuje`: ponowienie wysyłki do KSeF albo
bramki JPK mogłoby wysłać dokument drugi raz. Stan próby rozstrzyga tam
istniejący mechanizm prób (`uslugi/ksef.py`).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from eliczydlo.bledy import KolejkaError, NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "RODZAJE",
    "RODZAJE_BEZ_DEKODERA",
    "STANY_KONCOWE",
    "PARAMETRY",
    "Zadanie",
    "argumenty",
    "zlec",
    "pobierz_nastepne",
    "zakoncz",
    "stan",
    "porzuc_przeterminowane",
    "porzuc_zalegle_oczekujace",
]

# Zamknięta lista rodzajów zadań. Odpowiadają operacjom sieciowym z 
#: planu; mapa rodzaj -> adapter mieszka w `eliczydlo.worker.rodzaje`
#: (warstwa usług nie importuje klientów, reguła 2), a zgodność obu list
#: i ich zupełność wobec adapterów sieciowych pilnuje
#: `tests/test_kolejka_zupelnosc.py`.
RODZAJE: frozenset[str] = frozenset(
    {
        "ksef_pull",
        "ksef_zbiorcze",
        "ksef_dosylka",
        "ksef_ponow_wysylke",
        "ksef_zamknij_szkic",
        "ksef_identyfikator_zbiorczy",
        "faktura_wystaw",
        "faktura_wystaw_z_planu",
        "faktura_wznow_planu",
        "faktura_zaliczkowa",
        "faktura_korekta",
        "ksef_rozstrzygnij_probe",
        "jpk_wyslij_v7m",
        "jpk_wyslij_v7k",
        "jpk_dopytaj_status",
        "kontrahent_sprawdz",
        "kontrahent_gus_sprawdz",
        "kontrahent_vies_sprawdz",
        "rachunek_dostawcy_sprawdz",
        "kurs_nbp_pobierz",
        "wycena_zobowiazan_walutowych",
        "faktura_kurs_uzupelnij",
        "faktura_sprzedazy_kurs_uzupelnij",
        "faktura_zakup_zadekretuj",
        "maly_podatnik_kurs",
        "srodek_przyjmij",
        "cit_stawka_potwierdz",
        "cit_kurs_art38ae",
        "backup_wyslij",
        "backup_pliki",
        "edeklaracje_wyslij_test",
        "edeklaracje_wyslij_test_z_konfiguracji",
        "edeklaracje_status_test",
        "faktura_email",
        "podsumowanie_email",
        "aktualizacja_sprawdz",
        "ksef_wniosek_certyfikat",
        "bank_rozstrzygnij",
        "bank_roznica_uzupelnij",
    }
)

#: Rodzaje na liście, których parametrów nie da się przyjąć z JSON (rodzaj
#: -> powód odmowy w `zlec`; worker odmawia drugi raz, gdyby wiersz trafił
#: do kolejki inną drogą). Pusty od i: `faktura_wystaw`
#: przyjmuje napisy formularza (`pola`, `pozycje`), a dane faktury buduje
#: dopiero adapter `wystaw_fakture_z_formularza` przez
#: `klienci.formularze_faktury`. Mechanizm zostaje na przyszły rodzaj.
#:
# `edeklaracje_wyslij_test`: adapter wysyłki zeznania jest
#: sieciowy, więc ma rodzaj (`tests/test_kolejka_zupelnosc.py`), ale jego
#: argumentem jest kwota przychodu z danych autoryzujących, a `zlec` pisze
#: parametry do wiersza kolejki i do dziennika zdarzeń. Kwota nie może tam
#: trafić. Odmowa pada przed
#: jakimkolwiek zapisem. Strona wysyła rodzajem
#: `edeklaracje_wyslij_test_z_konfiguracji` (plik i okres; kwotę bierze
# worker z `[jpk] kwota_przychodu_{rok}`).
RODZAJE_BEZ_DEKODERA: dict[str, str] = {
    "edeklaracje_wyslij_test": (
        "dane autoryzujące (kwota przychodu z zeznania) nie przechodzą przez kolejkę "
        "ani dziennik zdarzeń; zleć `edeklaracje_wyslij_test_z_konfiguracji` (kwota z "
        "config.toml [jpk]) albo wyślij z okna lub poleceniem `edeklaracje wyslij`"
    ),
}

#: Parametry każdego rodzaju: nazwa argumentu adaptera -> typ w JSON.
#: `str`, `int`, `bool`, `data` (tekst ISO RRRR-MM-DD, adapter dostaje
#: `date`), `sciezka` (tekst, adapter dostaje `Path`), `procent` (napis jak w formularzu
#: stawki: `20`, `20%`, `20,5`; adapter dostaje ułamek `Decimal`, np. `0.20`), `kwota` (napis
#: rozumiany przez `core.kwoty.parsuj_kwote`, adapter dostaje `Decimal`;
#: liczba JSON jest odrzucana, bo `float` nie jest kwotą), `obiekt`
#: (słownik napisów, wartości logicznych i `null`), `lista_obiektow`
#: (lista takich słowników) i `lista` (niepusta lista niepustych napisów,
#: adapter dostaje krotkę: odbiorcy e-maila), `lista_int` (niepusta lista liczb całkowitych, adapter dostaje krotkę: id faktur). Dwa pierwsze rodzaje kolekcji
#: to napisy formularza faktury, które zamienia dopiero adapter. `?` na końcu
#: = pole wolno pominąć albo podać `null`. Nazwy to dokładnie argumenty
#: adaptera z `klienci/polecenia.py` poza `cfg`, `conn` i `kontekst`, co
#: sprawdza `tests/test_kolejka_zupelnosc.py`. Argumentów wstrzykiwanych w
#: testach (`client`, `http`, `klient`) kolejka nie przyjmuje.
PARAMETRY: dict[str, dict[str, str]] = {
    "ksef_pull": {"srodowisko": "str", "od_daty": "data?"},
    "ksef_zbiorcze": {"srodowisko": "str?"},
    "ksef_dosylka": {"srodowisko": "str?", "faktury": "lista_int?"},
    # Forma zapłaty idzie tylko dla ZAL w księgach spółki; zadanie bez niej nie dostaje klucza.
    "ksef_ponow_wysylke": {"faktura_id": "int", "forma_zaplaty": "str?"},
    # Zamknięcie szkicu po próbie: wszystkie trzy argumenty adaptera bez wartości domyślnej, więc wymagane.
    "ksef_zamknij_szkic": {"faktura_id": "int", "uzasadnienie": "str", "potwierdzono": "bool"},
    "ksef_identyfikator_zbiorczy": {"faktury_zakupu_ids": "lista_int", "srodowisko": "str?"},
    "faktura_wystaw": {
        "rok": "int",
        # Zbycie własnego środka trwałego albo wyposażenia w zawieszeniu (art. 25 ust. 2 pkt 3): jawna flaga.
        "zbycie_srodka_trwalego": "bool?",
        # Brak NIP (rodzaj `brak_id`, BrakID): klucz nie idzie wcale, bo pusty napis odmawia.
        "nabywca_nip": "str?",
        "srodowisko": "str?",
        "pola": "obiekt",
        "pozycje": "lista_obiektow",
        "potwierdzono_9a": "bool?",
        "potwierdzono_przesuniecie_progu_oss": "bool?",
        "tryb": "str?",
        # Zadeklarowany przypadek trybu offline (NULL = offline24,
        # art. 106nda ustawy o VAT; 'awaria'/'niedostepnosc'/'komunikat'
        # wg art. 106ne, 106nf, 106ng, 106nh, 106nha). Zapis o przypadkach
        # awaryjnych idzie do kolumny `faktura_sprzedazy.offline_przypadek`
        # (migracja 0052) i do dziennika zdarzeń.
        "offline_przypadek": "str?",
        "termin": "data?",
        "gtu": "str?",
        "tp": "bool?",
        # Faktura zastępująca odrzuconą: id wybrane z listy odrzuconych, pusty wybór to brak klucza.
        "zastepuje_fakture_id": "int?",
        "potwierdzono_zmiane_daty": "bool?",
    },
    "faktura_wystaw_z_planu": {
        "plan_id": "int",
        "srodowisko": "str?",
        "potwierdzono_9a": "bool?",
        "potwierdzono_przesuniecie_progu_oss": "bool?",
        "tryb": "str?",
        "data_wystawienia_nadpisana": "data?",
        "data_sprzedazy_nadpisana": "data?",
        # Okres rozliczeniowy usługi z art. 19a ust. 3 i 4 albo ust. 5 pkt 4: plan „podobnej” go nie niesie.
        "okres_od": "data?",
        "okres_do": "data?",
        # Potwierdzenie wywozu poza UE dla 0 EX do nabywcy z UE: plan go nie niesie, podaje je przy zatwierdzeniu.
        "potwierdzenie_wywozu": "bool?",
    },
    "faktura_wznow_planu": {"plan_id": "int"},
    "faktura_zaliczkowa": {
        "rodzaj": "str",
        "rok": "int",
        "nabywca_nip": "str",
        "srodowisko": "str",
        "pola": "obiekt",
        "pozycje": "lista_obiektow",
        "kwota_zaplaty": "str?",
        "stawka": "str?",
        "data_otrzymania": "str?",
        "forma_zaplaty": "str?",
        "zaliczki": "str?",
        "termin": "str?",
        "gtu": "str?",
        "tp": "bool?",
        "potwierdzono_9a": "bool?",
        "potwierdzono_przesuniecie_progu_oss": "bool?",
        "tryb": "str?",
        "zastepuje_fakture_id": "int?",
        "potwierdzono_zmiane_daty": "bool?",
    },
    # Korekta FV, ZAL i ROZ (`koryguj_fakture_z_formularza`): pozycje jako `LP:NETTO`, kwota
    # zapłaty ZAL jako napis, daty jako tekst ISO (adapter je zamienia przed rezerwacją numeru).
    "faktura_korekta": {
        "numer_korygowanej": "str",
        "srodowisko": "str?",
        "pozycje": "lista?",
        "kwota_zaplaty": "str?",
        "przyczyna": "str",
        "typ_korekty": "int",
        "data_wystawienia": "str",
        "termin": "str?",
        "przyczyna_od_wystawienia": "bool?",
        "data_przyczyny": "str?",
    },
    "ksef_rozstrzygnij_probe": {"proba_id": "int"},
    # `oczekiwany_sha256` jest opcjonalny: zadania zlecone przed aktualizacją go nie niosą.
    "jpk_wyslij_v7m": {
        "okres": "str",
        "srodowisko": "str",
        "tryb_autoryzacji": "str?",
        "oczekiwany_sha256": "str?",
    },
    "ksef_wniosek_certyfikat": {
        "srodowisko": "str",
        "typ": "str",
        "nazwa": "str?",
        "referencja": "str?",
    },
    "jpk_wyslij_v7k": {
        "okres": "str",
        "srodowisko": "str",
        "tryb_autoryzacji": "str?",
        "oczekiwany_sha256": "str?",
    },
    "jpk_dopytaj_status": {"okres": "str", "srodowisko": "str"},
    "kontrahent_sprawdz": {"nip": "str", "na_dzien": "data"},
    "kontrahent_gus_sprawdz": {"nip": "str", "srodowisko": "str?"},
    "kontrahent_vies_sprawdz": {"kod_vat": "str"},
    "rachunek_dostawcy_sprawdz": {
        "nip": "str",
        "rachunek": "str",
        "na_dzien": "data?",
        "faktura_zakupu_id": "int?",
        "kwota": "kwota?",
    },
    "kurs_nbp_pobierz": {"waluta": "str", "na_dzien": "data?"},
    # Zapłata z rachunku w walucie faktury idzie przez kurs NBP, a strona nie ma sieci, więc zleca rozstrzygnięcie
    # i uzupełnienie różnicy workerowi. Kwoty i kurs idą napisem z formularza (adapter je parsuje jak okno),
    # a odmowa domeny kończy zadanie stanem `blad`.
    "bank_rozstrzygnij": {
        "pozycja_id": "int",
        "faktura_id": "int",
        "typ": "str",
        "kurs_platnosci": "str?",
        "zaplata_mpp": "bool?",
        "kwota_waluty": "str?",
        "data_zlecenia": "str?",
        "zgoda_na_nadplate": "bool?",
        "potwierdz_srodek_trwaly": "bool?",
    },
    "bank_roznica_uzupelnij": {
        "pozycja_id": "int",
        "kurs_platnosci": "str?",
        "kwota_waluty": "str?",
        "potwierdz_srodek_trwaly": "bool?",
    },
    # Wycena zobowiązań na dzień bilansowy bierze kursy NBP z sieci (`kursy.nbp.kurs_obowiazujacy`), więc strona
    # tylko zleca. Okres wskazuje tylko identyfikator, a dzień bilansowy adapter bierze z okresu.
    "wycena_zobowiazan_walutowych": {"okres_id": "int"},
    # Odczyt kursu z NBP idzie przez sieć, więc zapis kursu do faktury też idzie przez kolejkę.
    "faktura_kurs_uzupelnij": {
        "faktura_zakupu_id": "int",
        "kurs": "str?",
        "tabela": "str?",
        "kurs_vat": "str?",
        "tabela_vat": "str?",
        "z_nbp": "bool?",
    },
    # Kurs KPiR faktury sprzedaży bierze się tylko z NBP.
    "faktura_sprzedazy_kurs_uzupelnij": {"faktura_id": "int", "z_nbp": "bool?"},
    # Kurs euro małego podatnika z NBP idzie z sieci, a strona nie ma sieci, więc tylko zleca.
    # Dekret zakupu w walucie obcej bierze kurs NBP dnia operacji, więc zapis idzie przez kolejkę.
    # Proporcja idzie napisem z formularza (`0,5` albo `50%`), a adapter parsuje ją jak przy odliczeniu.
    # Konto kosztu nie jest obowiązkowe na poziomie zlecenia: faktura zaliczkowa (ZAL) go nie ma, a zwykłą
    # fakturę usługa odrzuci, gdy go brakuje. Te same pola niesie okno, strona i `ksiegi dekret zakup`.
    "faktura_zakup_zadekretuj": {
        "faktura_zakupu_id": "int",
        "konto_kosztu": "str?",
        "termin": "data",
        "odliczenie": "str",
        "proporcja": "str?",
        "podstawa_czesciowego": "str?",
        "srodek_trwaly": "bool",
        "konto_zaliczek": "str?",
        "zaliczki": "lista_int?",
        "nie_rozlicza_zaliczek": "bool?",
        "w_biezacym_okresie": "bool?",
    },
    "maly_podatnik_kurs": {"rok": "int"},
    # Metoda jednorazowa liczy limit z kursu euro z NBP (art. 22k ust. 12), więc przyjęcie idzie z sieci.
    "srodek_przyjmij": {
        "nazwa": "str",
        "kst": "str",
        "data_przyjecia": "data",
        "wartosc_poczatkowa": "kwota",
        "stawka_amortyzacji_roczna": "procent?",
        "faktura_zakupu_id": "int?",
        "metoda": "str?",
        "kategoria_samochodu": "str?",
        "uzywany": "bool?",
        "uprawnienie_jednorazowe": "bool?",
        # Pola z formularza przyjęcia i okna, które adapter przyjmuje obok odpisu. Bez nich zadanie gubi je po cichu,
        # więc WNiP z odpisem jednorazowym zapisałby się jako zwykły składnik.
        "rodzaj_stawki": "str?",
        "potwierdzam_niemieszkalny": "bool?",
        "potwierdzam_placowke": "bool?",
        "rodzaj_skladnika": "str?",
        "rodzaj_wnip": "str?",
    },
    "cit_stawka_potwierdz": {
        "okres_id": "int",
        "ust_1a": "bool",
        "ust_1c": "bool",
        "zyski_kapitalowe": "bool",
    },
    "cit_kurs_art38ae": {"okres_id": "int"},
    "backup_wyslij": {"zrzut": "sciezka"},
    "backup_pliki": {},
    # Sprawdzenie GitHub Releases nie ma parametrów: wersja programu jest
    # znana wątkowi workera, a adres wydań jest stałą modułu, nie daną
    # formularza.
    "aktualizacja_sprawdz": {},
    # Bez `kwota_przychodu`: tego rodzaju `zlec` nie przyjmuje (RODZAJE_BEZ_DEKODERA).
    "edeklaracje_wyslij_test": {"sciezka_xml": "sciezka", "okres": "str?"},
    "edeklaracje_wyslij_test_z_konfiguracji": {"sciezka_xml": "sciezka", "okres": "str?", "sha256": "str?"},
    "edeklaracje_status_test": {"ref_id": "str", "sciezka_xml": "sciezka", "okres": "str?"},
    "faktura_email": {"faktura_id": "int", "odbiorcy": "lista", "tresc": "str?"},
    "podsumowanie_email": {"okres": "str", "odbiorcy": "lista", "tresc": "str?"},
}

STANY_KONCOWE: frozenset[str] = frozenset({"zakonczone", "blad"})

_ENCJA = "kolejka_zadan"


@dataclass(frozen=True)
class Zadanie:
    id: int
    token_operacji: str
    rodzaj: str
    parametry: dict[str, Any]
    stan: str
    wynik: dict[str, Any] | None
    zlecono_ts: str
    rozpoczeto_ts: str | None
    zakonczono_ts: str | None
    command_id: str | None

    @property
    def zakonczone(self) -> bool:
        return self.stan in STANY_KONCOWE


_KOLUMNY = (
    "id, token_operacji, rodzaj, parametry, stan, wynik, zlecono_ts, "
    "rozpoczeto_ts, zakonczono_ts, command_id"
)


def _zadanie(wiersz: sqlite3.Row | tuple[Any, ...]) -> Zadanie:
    return Zadanie(
        id=int(wiersz[0]),
        token_operacji=str(wiersz[1]),
        rodzaj=str(wiersz[2]),
        parametry=json.loads(wiersz[3]),
        stan=str(wiersz[4]),
        wynik=None if wiersz[5] is None else json.loads(wiersz[5]),
        zlecono_ts=str(wiersz[6]),
        rozpoczeto_ts=wiersz[7],
        zakonczono_ts=wiersz[8],
        command_id=wiersz[9],
    )


def _json(wartosc: dict[str, Any]) -> str:
    return json.dumps(wartosc, ensure_ascii=False, sort_keys=True)


def _obiekt_napisow(wartosc: Any) -> bool:
    """Słownik o kluczach tekstowych i wartościach tekstowych, logicznych
    albo `null` (liczba JSON to `float`, a kwoty i ilości są napisami)."""
    return isinstance(wartosc, dict) and all(
        isinstance(klucz, str) and (v is None or isinstance(v, (str, bool)))
        for klucz, v in wartosc.items()
    )


def argumenty(rodzaj: str, parametry: dict[str, Any]) -> dict[str, Any]:
    """Parametry z JSON jako argumenty adaptera (daty jako `date`,
    ścieżki jako `Path`). `KolejkaError` przy nieznanym albo brakującym
    polu i przy złym typie. Woła to `zlec` (odmowa przy przyjęciu, zanim
    strona potwierdzi zlecenie) i worker (wiersz mógł trafić do tabeli
    inną drogą)."""
    if rodzaj not in PARAMETRY:
        raise KolejkaError(f"Rodzaj zadania {rodzaj!r} nie ma opisu parametrów.", kod="kolejka.nieznany_rodzaj")
    opis = PARAMETRY[rodzaj]
    nieznane = sorted(set(parametry) - set(opis))
    if nieznane:
        raise KolejkaError(f"Zadanie {rodzaj!r} nie przyjmuje pól: {', '.join(nieznane)}.", kod="kolejka.parametry")
    wynik: dict[str, Any] = {}
    for nazwa, typ in opis.items():
        opcjonalne = typ.endswith("?")
        typ = typ.rstrip("?")
        wartosc = parametry.get(nazwa)
        if wartosc is None:
            if not opcjonalne:
                raise KolejkaError(f"Zadanie {rodzaj!r} wymaga pola {nazwa!r}.", kod="kolejka.parametry")
            continue
        if typ == "int" and isinstance(wartosc, int) and not isinstance(wartosc, bool):
            wynik[nazwa] = wartosc
        elif typ == "bool" and isinstance(wartosc, bool):
            wynik[nazwa] = wartosc
        elif typ == "obiekt" and _obiekt_napisow(wartosc):
            wynik[nazwa] = wartosc
        elif (
            typ == "lista_obiektow"
            and isinstance(wartosc, list)
            and wartosc
            and all(_obiekt_napisow(element) for element in wartosc)
        ):
            wynik[nazwa] = wartosc
        elif (
            typ == "lista"
            and isinstance(wartosc, list)
            and wartosc
            and all(isinstance(element, str) and element for element in wartosc)
        ):
            # Krotka, nie lista: adapter odbiorców e-maila bierze niezmienne
            # `tuple[str, ...]`, tak samo jak wołają go okno i wiersz poleceń.
            wynik[nazwa] = tuple(wartosc)
        elif (
            typ == "lista_int"
            and isinstance(wartosc, list)
            and wartosc
            and all(isinstance(element, int) and not isinstance(element, bool) for element in wartosc)
        ):
            wynik[nazwa] = tuple(wartosc)
        elif typ in ("str", "data", "sciezka", "kwota", "procent") and isinstance(wartosc, str) and wartosc:
            if typ == "data":
                try:
                    wynik[nazwa] = date.fromisoformat(wartosc)
                except ValueError as blad:
                    raise KolejkaError(
                        f"Pole {nazwa!r} zadania {rodzaj!r}: {wartosc!r} nie jest datą RRRR-MM-DD.", kod="kolejka.parametry"
                    ) from blad
            elif typ == "kwota":
                try:
                    wynik[nazwa] = parsuj_kwote(wartosc)
                except NieprawidloweDaneError as blad:
                    raise KolejkaError(
                        f"Pole {nazwa!r} zadania {rodzaj!r}: {wartosc!r} nie jest kwotą.", kod="kolejka.parametry"
                    ) from blad
            elif typ == "procent":
                try:
                    wynik[nazwa] = parsuj_procent(wartosc)
                except NieprawidloweDaneError as blad:
                    raise KolejkaError(
                        f"Pole {nazwa!r} zadania {rodzaj!r}: {wartosc!r} nie jest procentem.", kod="kolejka.parametry"
                    ) from blad
            elif typ == "sciezka":
                wynik[nazwa] = Path(wartosc)
            else:
                wynik[nazwa] = wartosc
        else:
            raise KolejkaError(
                f"Pole {nazwa!r} zadania {rodzaj!r} ma mieć typ {typ}, a ma {wartosc!r}.", kod="kolejka.parametry"
            )
    return wynik


def stan(conn: sqlite3.Connection, token_operacji: str) -> Zadanie | None:
    """Zadanie o tym tokenie albo `None`. Czysty odczyt (ekran odpytuje go
    co kilka sekund do stanu końcowego)."""
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM kolejka_zadan WHERE token_operacji = ?",
        (token_operacji,),
    ).fetchone()
    return None if wiersz is None else _zadanie(wiersz)


def _po_id(conn: sqlite3.Connection, zadanie_id: int) -> Zadanie:
    wiersz = conn.execute(
        f"SELECT {_KOLUMNY} FROM kolejka_zadan WHERE id = ?", (zadanie_id,)
    ).fetchone()
    if wiersz is None:
        raise KolejkaError(f"Nie ma zadania nr {zadanie_id} w kolejce.", kod="kolejka.zadanie_nieznane")
    return _zadanie(wiersz)


def _skutek_zadania(zadanie: Zadanie) -> str:
    """Co zadanie zrobiło przy poprzednim tokenie. Po błędzie program nie wie, czy zanim padło, coś już
    zapisało (np. zarezerwowało numer), więc nie wydaje drugiego zadania pod tym tokenem: sprawdza to człowiek."""
    if zadanie.stan == "blad":
        opis = (zadanie.wynik or {}).get("blad", "")
        return (
            f"Zadanie zakończyło się błędem: {opis} Program nie wie, czy zanim padło, coś już zapisało, "
            "więc tym samym tokenem nie wysyła drugiego zadania. Sprawdź listę i odśwież stronę, zanim ponowisz."
        )
    if zadanie.stan == "zakonczone":
        return "Zadanie zostało już wykonane. Odśwież stronę, żeby wysłać nową operację."
    return "Zadanie wciąż trwa albo się przerwało. Odśwież stronę i sprawdź skutek, zanim ponowisz."


def zlec(
    conn: sqlite3.Connection,
    token_operacji: str,
    rodzaj: str,
    parametry: dict[str, Any],
    *,
    kontekst: Kontekst,
) -> Zadanie:
    """Przyjmuje zadanie albo zwraca to, które już przyjęto z tym tokenem.

    Drugi POST z tym samym tokenem, rodzajem i parametrami dostaje PIERWSZE
    zadanie: bez drugiego wiersza i bez drugiego wpisu w dzienniku.
    Ten sam token z czymś innym to `KolejkaError`."""
    if rodzaj not in RODZAJE:
        raise KolejkaError(
            f"Rodzaj zadania {rodzaj!r} nie jest na zamkniętej liście kolejki: "
            + ", ".join(sorted(RODZAJE)), kod="kolejka.nieznany_rodzaj"
        )
    if rodzaj in RODZAJE_BEZ_DEKODERA:
        raise KolejkaError(
            f"Kolejka nie przyjmuje zadania {rodzaj!r}: {RODZAJE_BEZ_DEKODERA[rodzaj]}.", kod="kolejka.brak_dekodera"
        )
    argumenty(rodzaj, parametry)
    if len(token_operacji) < 16:
        raise KolejkaError("Token operacji jest za krótki (co najmniej 16 znaków).", kod="kolejka.token_za_krotki")
    parametry_json = _json(parametry)

    with operacja(conn, kontekst), transakcja(conn):
        istniejace = stan(conn, token_operacji)
        if istniejace is not None:
            if istniejace.rodzaj != rodzaj or _json(istniejace.parametry) != parametry_json:
                raise KolejkaError(
                    f"Token operacji użyty już dla zadania nr {istniejace.id} "
                    f"({istniejace.rodzaj}) z innymi danymi. {_skutek_zadania(istniejace)}",
                    kod="kolejka.konflikt_tokenu",
                )
            return istniejace
        kursor = conn.execute(
            "INSERT INTO kolejka_zadan (token_operacji, rodzaj, parametry, command_id) "
            "VALUES (?, ?, ?, ?)",
            (token_operacji, rodzaj, parametry_json, kontekst.command_id),
        )
        zadanie_id = int(kursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            "kolejka_zlecono",
            _ENCJA,
            dane_po={"rodzaj": rodzaj, "parametry": parametry},
            encja_id=zadanie_id,
        )
        return _po_id(conn, zadanie_id)


def pobierz_nastepne(conn: sqlite3.Connection, *, kontekst: Kontekst) -> Zadanie | None:
    """Najstarsze zadanie `oczekuje`, przestawione na `w_toku` w tej samej
    transakcji `BEGIN IMMEDIATE`. `None`, gdy kolejka jest pusta."""
    with operacja(conn, kontekst), transakcja(conn):
        wiersz = conn.execute(
            "SELECT id FROM kolejka_zadan WHERE stan = 'oczekuje' ORDER BY id LIMIT 1"
        ).fetchone()
        if wiersz is None:
            return None
        conn.execute(
            "UPDATE kolejka_zadan SET stan = 'w_toku', "
            "rozpoczeto_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (wiersz[0],),
        )
        return _po_id(conn, int(wiersz[0]))


#: Zapis wyniku ponawia się, gdy inne połączenie chwilowo trzyma blokadę bazy (kopia, dopytanie, drugi
#: worker). Po ostatniej próbie błąd idzie dalej jak dotąd, a wynik zostaje w `w_toku`.
_PROBY_ZAPISU_WYNIKU = 60
_ODSTEP_ZAPISU_WYNIKU_S = 1.0


def _baza_zajeta(blad: sqlite3.OperationalError) -> bool:
    komunikat = str(blad).lower()
    return "locked" in komunikat or "busy" in komunikat


def zakoncz(
    conn: sqlite3.Connection,
    zadanie_id: int,
    *,
    wynik: dict[str, Any] | None = None,
    blad: str | None = None,
    kontekst: Kontekst,
) -> Zadanie:
    """Zapisuje wynik zadania `w_toku`: `zakonczone` z `wynik` albo `blad`
    z opisem. Zadanie w innym stanie to odmowa: zakończenie dwa razy
    nadpisałoby pierwszy, prawdziwy wynik.

    Zapis ponawia się przy zajętej bazie (`_PROBY_ZAPISU_WYNIKU`). Robi to usługa, a nie adapter, bo worker
    nie importuje `sqlite3`."""
    if (wynik is None) == (blad is None):
        raise KolejkaError("Podaj dokładnie jedno: wynik albo opis błędu.", kod="kolejka.wynik_albo_blad")
    nowy_stan = "zakonczone" if blad is None else "blad"
    tresc = wynik if blad is None else {"blad": blad}
    assert tresc is not None
    proba = 1
    while True:
        try:
            return _zapisz_zakonczenie(conn, zadanie_id, nowy_stan=nowy_stan, tresc=tresc, kontekst=kontekst)
        except sqlite3.OperationalError as blad_bazy:
            if not _baza_zajeta(blad_bazy) or proba >= _PROBY_ZAPISU_WYNIKU:
                raise
            print(
                f"Zapis wyniku zadania nr {zadanie_id}: baza zajęta (próba {proba} z {_PROBY_ZAPISU_WYNIKU}), "
                f"ponawiam za {_ODSTEP_ZAPISU_WYNIKU_S:g} s: {blad_bazy}",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(_ODSTEP_ZAPISU_WYNIKU_S)
            proba += 1


def _zapisz_zakonczenie(
    conn: sqlite3.Connection,
    zadanie_id: int,
    *,
    nowy_stan: str,
    tresc: dict[str, Any],
    kontekst: Kontekst,
) -> Zadanie:
    with operacja(conn, kontekst), transakcja(conn):
        biezace = _po_id(conn, zadanie_id)
        if biezace.stan != "w_toku":
            raise KolejkaError(
                f"Zadanie nr {zadanie_id} ma stan {biezace.stan!r}, a zakończyć "
                "można tylko zadanie w toku.", kod="kolejka.zly_stan_do_zakonczenia"
            )
        conn.execute(
            "UPDATE kolejka_zadan SET stan = ?, wynik = ?, "
            "zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (nowy_stan, _json(tresc), zadanie_id),
        )
        dziennik.zapisz(
            conn,
            "kolejka_zakonczono" if nowy_stan == "zakonczone" else "kolejka_blad",
            _ENCJA,
            dane_przed={"stan": "w_toku"},
            dane_po={"stan": nowy_stan, "rodzaj": biezace.rodzaj, "wynik": tresc},
            encja_id=zadanie_id,
        )
        return _po_id(conn, zadanie_id)


def porzuc_przeterminowane(
    conn: sqlite3.Connection, *, limit_sekund: int, kontekst: Kontekst
) -> tuple[int, ...]:
    """Zadania `w_toku` starsze niż `limit_sekund` przechodzą w `blad` z
    opisem porzucenia. Bez ponawiania (docstring modułu). Zwraca numery
    porzuconych zadań."""
    if limit_sekund <= 0:
        raise KolejkaError("Limit porzucenia musi być dodatni.", kod="kolejka.limit_porzucenia")
    with operacja(conn, kontekst), transakcja(conn):
        ids = tuple(
            int(w[0])
            for w in conn.execute(
                "SELECT id FROM kolejka_zadan WHERE stan = 'w_toku' AND rozpoczeto_ts < "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) ORDER BY id",
                (f"-{int(limit_sekund)} seconds",),
            )
        )
        for zadanie_id in ids:
            opis = (
                f"Zadanie porzucone: w toku dłużej niż {limit_sekund} s (worker przerwał "
                "pracę). Nie jest ponawiane; sprawdź stan operacji przed zleceniem jej "
                "jeszcze raz."
            )
            conn.execute(
                "UPDATE kolejka_zadan SET stan = 'blad', wynik = ?, "
                "zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                (_json({"blad": opis}), zadanie_id),
            )
            dziennik.zapisz(
                conn,
                "kolejka_porzucono",
                _ENCJA,
                dane_przed={"stan": "w_toku"},
                dane_po={"stan": "blad", "blad": opis},
                encja_id=zadanie_id,
            )
        return ids


def porzuc_zalegle_oczekujace(
    conn: sqlite3.Connection, *, limit_sekund: int, kontekst: Kontekst
) -> tuple[int, ...]:
    """Zadania `oczekuje` zlecone dawniej niż `limit_sekund` przechodzą w `blad`.

    Woła je worker przy pierwszym otwarciu bazy firmy z rejestru w procesie: zadanie zlecone, gdy worker
    tej firmy nie obsługiwał, mogło już zostać zrobione z okna albo wiersza poleceń. Bez ponawiania, jak
    `porzuc_przeterminowane`. Zwraca numery porzuconych zadań."""
    if limit_sekund <= 0:
        raise KolejkaError("Limit porzucenia musi być dodatni.", kod="kolejka.limit_porzucenia")
    with operacja(conn, kontekst), transakcja(conn):
        ids = tuple(
            int(w[0])
            for w in conn.execute(
                "SELECT id FROM kolejka_zadan WHERE stan = 'oczekuje' AND zlecono_ts < "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) ORDER BY id",
                (f"-{int(limit_sekund)} seconds",),
            )
        )
        for zadanie_id in ids:
            opis = "Nie wykonano: worker nie obsługiwał tej firmy. Sprawdź stan i zleć ponownie."
            conn.execute(
                "UPDATE kolejka_zadan SET stan = 'blad', wynik = ?, "
                "zakonczono_ts = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                (_json({"blad": opis}), zadanie_id),
            )
            dziennik.zapisz(
                conn,
                "kolejka_porzucono",
                _ENCJA,
                dane_przed={"stan": "oczekuje"},
                dane_po={"stan": "blad", "blad": opis},
                encja_id=zadanie_id,
            )
        return ids

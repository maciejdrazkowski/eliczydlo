"""Otwarcie likwidacji spółki: data i podstawa (uchwała albo wpis), skrócenie okresu obrotowego
do dnia przed otwarciem i pierwszy okres likwidacji (migracja 0197).

Księgi zamyka się na dzień przed otwarciem (UoR art. 12 ust. 2 pkt 6). Ten dzień
kończy rok podatkowy spółki (CIT art. 8 ust. 6), więc okres obrotowy, który go
obejmuje, zostaje skrócony do tego dnia. Otwarcie nie zamyka go samo: zamknięcie
(przeksięgowanie wyniku na 860, pieczęć) to osobne polecenie `ksiegi zamknij`,
z terminem 3 miesięcy od dnia otwarcia. Od dnia otwarcia zaczyna się nowy okres
likwidacji. Bilans otwarcia likwidacji nie jest nowym dekretem:
model okresów przenosi salda netto ruchów sprzed granicy (`ksiegi.model`).

Otwarcie nie wykonuje się samo przez zegar. Wpisuje je człowiek z datą i podstawą
(CLI, okno, strona), a terminy liczy `uslugi.skrzynka`.

Ogłoszenie o otwarciu i wezwaniu wierzycieli (KSH art. 279) wpisuje się osobno, już po
otwarciu. Od jego daty liczy się najwcześniejszy podział majątku (KSH art. 286 § 1).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.db import wymagany_lastrowid
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.ksiegi import model as ksiegi_model
from eliczydlo.podatki.dywidenda import dodaj_miesiace
from eliczydlo.uslugi import ksiegi_dokumenty as uslugi_ksiegi_dokumenty
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class Likwidacja:
    id: int
    data_otwarcia: date
    podstawa: str
    okres_przed_id: int
    okres_id: int
    #: Dzień ogłoszenia o otwarciu i wezwaniu wierzycieli; `None`, dopóki go nie wpisano.
    data_ogloszenia: date | None


@dataclass(frozen=True)
class WynikOtwarcia:
    likwidacja_id: int
    data_otwarcia: date
    #: Ostatni dzień okresu przed otwarciem (dzień przed `data_otwarcia`). Ten okres
    #: zostaje otwarty, chyba że był zamknięty wcześniej; zamyka go `ksiegi zamknij`.
    ostatni_dzien_okresu_przed: date
    okres_przed_id: int
    okres_przed_nazwa: str
    #: `True`, gdy okres przed otwarciem był już zamknięty (otwarcie go nie rusza).
    okres_przed_zamkniety: bool
    okres_likwidacji_nazwa: str
    #: Ostatni dzień pierwszego okresu likwidacji.
    koniec_okresu_likwidacji: date
    #: Dekrety z datą od dnia otwarcia, przypisane do okresu likwidacji z zachowaniem numerów.
    przeniesione_dekrety: int


@dataclass(frozen=True)
class WynikOgloszenia:
    likwidacja_id: int
    data_ogloszenia: date
    #: Pierwszy dzień, w którym wolno dzielić majątek (KSH art. 286 § 1), czyli dzień po upływie sześciu miesięcy od ogłoszenia.
    podzial_najwczesniej: date


#: Miesiące od ogłoszenia do upływu terminu, po którym wolno dzielić majątek (KSH art. 286 § 1).
_MIESIECY_DO_PODZIALU = 6


def stan(conn: sqlite3.Connection) -> Likwidacja | None:
    """Otwarta likwidacja spółki albo `None`. Czysty odczyt."""
    wiersz = conn.execute(
        "SELECT id, data_otwarcia, podstawa, okres_przed_id, okres_id, data_ogloszenia FROM likwidacja"
    ).fetchone()
    if wiersz is None:
        return None
    return Likwidacja(
        id=int(wiersz[0]),
        data_otwarcia=date.fromisoformat(wiersz[1]),
        podstawa=wiersz[2],
        okres_przed_id=int(wiersz[3]),
        okres_id=int(wiersz[4]),
        data_ogloszenia=None if wiersz[5] is None else date.fromisoformat(wiersz[5]),
    )


def podzial_najwczesniej(data_ogloszenia: date) -> date:
    """Pierwszy dzień, w którym wolno dzielić majątek między wspólników.

    KSH art. 286 § 1 zakazuje podziału „przed upływem sześciu miesięcy od daty ogłoszenia”. Termin oznaczony
    w miesiącach, według art. 112 KC, „kończy się z upływem dnia, który nazwą lub datą odpowiada początkowemu
    dniowi terminu, a gdyby takiego dnia w ostatnim miesiącu nie było - w ostatnim dniu tego miesiąca”. Upływ wypada więc
    na koniec tego dnia, a podział jest dozwolony od dnia następnego: ogłoszenie 15.10.2027 kończy termin 15.04.2028,
    a podział wolno od 16.04.2028. Ogłoszenie 31.08.2027 kończy termin 29.02.2028 (rok przestępny), a podział od 1.03.2028."""
    koniec_terminu = dodaj_miesiace(data_ogloszenia, _MIESIECY_DO_PODZIALU)
    return koniec_terminu + timedelta(days=1)


def _wymagaj_spolki(cfg: Konfiguracja) -> None:
    if not uslugi_ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        raise NieprawidloweDaneError(
            "Likwidacja dotyczy spółki prowadzącej księgi rachunkowe. Jednoosobowa "
            "działalność kończy się zakończeniem (`dzialalnosc zakonczenie`), nie likwidacją.",
            kod="likwidacja.nie_spolka",
        )


def _parsuj_date(tekst: str, czego: str = "otwarcia likwidacji") -> date:
    try:
        return date.fromisoformat(tekst.strip())
    except (ValueError, AttributeError) as blad:
        raise NieprawidloweDaneError(
            f"„{tekst}” nie jest poprawną datą {czego}, wpisz jako RRRR-MM-DD, "
            "np. 2027-09-30.",
            kod="likwidacja.zla_data",
        ) from blad


def _wymagaj_zapisow_do_konca(
    conn: sqlite3.Connection, okres: ksiegi_model.OkresObrotowy, koniec: date
) -> None:
    """Zapisy od dnia otwarcia przechodzą do okresu likwidacji, więc muszą się w nim zmieścić. Dłuższy rok
    obrotowy może mieć zapisy po końcu pierwszego okresu likwidacji, a na nie okresu jeszcze nie ma."""
    wiersz = conn.execute(
        "SELECT numer, data_operacji FROM dekret WHERE okres_id = ? AND data_operacji > ? "
        "ORDER BY data_operacji, numer LIMIT 1",
        (okres.id, koniec.isoformat()),
    ).fetchone()
    if wiersz is not None:
        raise NieprawidloweDaneError(
            f"Dekret nr {wiersz[0]} z {wiersz[1]} w okresie „{okres.nazwa}” leży po {koniec.isoformat()}, "
            "ostatnim dniu pierwszego okresu likwidacji. Program nie rozdziela zapisów roku na więcej niż dwa "
            "okresy, więc takiej likwidacji nie otworzy.",
            kod="likwidacja.zapisy_po_dniu",
        )


def _przenies_zapisy(conn: sqlite3.Connection, *, z_okresu: int, do_okresu: int, od: date) -> int:
    """Przypisuje do okresu likwidacji dekrety i różnice podatkowe z datą od dnia otwarcia. Numery dekretów,
    daty i kwoty zostają (wyzwalacz z migracji 0293 nie dopuszcza innej zmiany). Zwraca liczbę dekretów."""
    ile = conn.execute(
        "UPDATE dekret SET okres_id = ? WHERE okres_id = ? AND data_operacji >= ?",
        (do_okresu, z_okresu, od.isoformat()),
    ).rowcount
    conn.execute(
        "UPDATE roznica_podatkowa SET okres_id = ? WHERE okres_id = ? AND data_ujecia >= ?",
        (do_okresu, z_okresu, od.isoformat()),
    )
    return ile


def _wymagaj_nie_z_przyszlosci(data: date, dzis: date) -> None:
    """Wpis otwarcia i skrócenia okresu nie da się cofnąć, więc otwarcia z przyszłą datą nie wpisuje się
    z wyprzedzeniem: człowiek wpisuje je w dniu uchwały albo później."""
    if data > dzis:
        raise NieprawidloweDaneError(
            f"Otwarcie likwidacji z datą {data.isoformat()} jest późniejsze niż dziś ({dzis.isoformat()}). "
            "Wpis otwarcia i skrócenia okresu nie da się cofnąć, więc wpisz otwarcie w dniu uchwały albo później.",
            kod="likwidacja.data_z_przyszlosci",
        )


def _wzor_przyjetego_roku(conn: sqlite3.Connection, okres_przed: ksiegi_model.OkresObrotowy) -> date | None:
    """Dzień i miesiąc, od których zaczyna się przyjęty rok obrotowy, albo `None`, gdy zapisy tego nie wskazują.

    Kolejność od najmocniejszego znaku: początek zapisany na okresie przed otwarciem, początek zapisany na
    wcześniejszym okresie, okres trwający dokładnie dwanaście miesięcy (jego pierwszy dzień to początek roku),
    a dla okresu od 1 stycznia rok kalendarzowy, bo bez zapisanego początku rok zaczyna się 1 stycznia. Okres
    zaczynający się w innym dniu, bez żadnego z tych znaków, nie mówi, kiedy zaczyna się rok: program nie zgaduje."""
    if okres_przed.poczatek_roku_obrotowego is not None:
        return okres_przed.poczatek_roku_obrotowego
    wczesniejsze = [o for o in ksiegi_model.okresy(conn) if o.data_od < okres_przed.data_od]
    for okres in reversed(wczesniejsze):
        if okres.poczatek_roku_obrotowego is not None:
            return okres.poczatek_roku_obrotowego
    for okres in [okres_przed, *reversed(wczesniejsze)]:
        if okres.data_do == ksiegi_model.koniec_okresu_miesiecy(okres.data_od, 12):
            return okres.data_od
    if okres_przed.data_od.month == 1 and okres_przed.data_od.day == 1:
        return okres_przed.data_od
    return None


def _koniec_przyjetego_roku(
    conn: sqlite3.Connection,
    okres_przed: ksiegi_model.OkresObrotowy,
    data: date,
    koniec_roku: date | None,
) -> date:
    """Ostatni dzień pierwszego okresu likwidacji: koniec przyjętego roku obrotowego, w którym leży dzień otwarcia
    (CIT art. 8 ust. 6). Rok zaczyna się w dniu z `_wzor_przyjetego_roku`, a jego koniec to dzień przed tym samym dniem
    rok później. Nie jest to dzień przed otwarciem plus dwanaście miesięcy: ten dzień może wypadać w środku roku.

    Gdy zapisy nie wskazują początku roku, a okres przed otwarciem sięga poza dzień przed otwarciem, jego zapisany
    koniec jest końcem przyjętego roku: właściciel ustalił go przy zakładaniu okresu, a okres i tak zostanie skrócony.
    Gdy okres kończy się dniem przed otwarciem, nie wskazuje on końca roku i koniec podaje człowiek (`koniec_roku`),
    a program sprawdza, czy jego rok obejmuje dzień otwarcia. Gdy zapisy wskazują koniec, program nie przyjmuje innego."""
    dzien_przed = data - timedelta(days=1)
    wzor = _wzor_przyjetego_roku(conn, okres_przed)
    if wzor is None and okres_przed.data_do > dzien_przed:
        if koniec_roku is not None and koniec_roku != okres_przed.data_do:
            raise NieprawidloweDaneError(
                f"Okres „{okres_przed.nazwa}” kończy się {okres_przed.data_do.isoformat()} i sięga poza dzień przed "
                f"otwarciem {data.isoformat()}, więc ten koniec jest końcem przyjętego roku obrotowego. Podano "
                f"{koniec_roku.isoformat()}, a program nie przyjmuje innego końca niż ten z zapisów: popraw pole „Koniec "
                "przyjętego roku obrotowego” (w wierszu poleceń `--koniec-roku`) albo zostaw je puste.",
                kod="likwidacja.koniec_roku_sprzeczny",
            )
        return okres_przed.data_do
    if wzor is None:
        if koniec_roku is None:
            raise NieprawidloweDaneError(
                f"Nie wiadomo, kiedy zaczyna się przyjęty rok obrotowy: okres „{okres_przed.nazwa}” zaczyna się "
                f"{okres_przed.data_od.isoformat()}, nie ma zapisanego początku roku, a wcześniejsze okresy go nie "
                "wskazują. Program nie zgaduje końca roku. Podaj w polu „Koniec przyjętego roku obrotowego” ostatni "
                "dzień przyjętego roku obrotowego, w którym leży dzień otwarcia (w wierszu poleceń `--koniec-roku RRRR-MM-DD`).",
                kod="likwidacja.przyjety_rok_nieznany",
            )
        if (koniec_roku + timedelta(days=1)).day != 1:
            raise NieprawidloweDaneError(
                f"Koniec przyjętego roku obrotowego {koniec_roku.isoformat()} nie jest ostatnim dniem miesiąca. "
                "Gdy zapisy nie wskazują początku roku, program przyjmuje koniec tylko jako ostatni dzień miesiąca: "
                "literówka w dniu zmieniłaby koniec likwidacji, a tego wpisu nie da się cofnąć.",
                kod="likwidacja.koniec_roku_nie_koniec_miesiaca",
            )
        poczatek_podanego = dodaj_miesiace(koniec_roku + timedelta(days=1), -12)
        if not poczatek_podanego <= data <= koniec_roku:
            raise NieprawidloweDaneError(
                f"Koniec roku {koniec_roku.isoformat()} nie obejmuje dnia otwarcia {data.isoformat()}: rok obrotowy "
                f"kończący się {koniec_roku.isoformat()} zaczyna się {poczatek_podanego.isoformat()}. "
                "Podaj w polu „Koniec przyjętego roku obrotowego” (w wierszu poleceń `--koniec-roku`) koniec roku, w którym leży dzień otwarcia.",
                kod="likwidacja.koniec_roku_nie_obejmuje_otwarcia",
            )
        return koniec_roku
    koniec = ksiegi_model.koniec_okresu_miesiecy(ksiegi_model.poczatek_przyjetego_roku(data, wzor), 12)
    if koniec_roku is not None and koniec_roku != koniec:
        raise NieprawidloweDaneError(
            f"Zapisy wskazują, że przyjęty rok obrotowy, w którym leży dzień otwarcia {data.isoformat()}, kończy się "
            f"{koniec.isoformat()}, a podano {koniec_roku.isoformat()}. Program nie przyjmuje innego końca roku niż ten "
            "z zapisów: popraw pole „Koniec przyjętego roku obrotowego” (w wierszu poleceń `--koniec-roku`) albo zostaw je puste.",
            kod="likwidacja.koniec_roku_sprzeczny",
        )
    return koniec


def _okres_likwidacji_istniejacy(
    nachodzace: list[ksiegi_model.OkresObrotowy], data: date, koniec: date
) -> ksiegi_model.OkresObrotowy | None:
    """Okres likwidacji, który już leży dokładnie od dnia otwarcia do końca roku, albo `None`, gdy
    przedział od otwarcia do końca roku nie nachodzi na żaden okres.

    Każdy inny nachodzący okres to odmowa przed zapisem: bez niej wpis kończyłby się wyjątkiem bazy
    z wyzwalacza nakładania okresów. Program nie zmienia ani nie usuwa istniejących okresów."""
    if not nachodzace:
        return None
    if len(nachodzace) == 1 and nachodzace[0].data_od == data and nachodzace[0].data_do == koniec:
        okres = nachodzace[0]
        if okres.status == "zamkniety":
            raise NieprawidloweDaneError(
                f"Okres „{okres.nazwa}” ({okres.data_od.isoformat()}–{okres.data_do.isoformat()}), który "
                "miałby być okresem likwidacji, jest zamknięty. Nie da się w nim zaksięgować likwidacji.",
                kod="likwidacja.okres_likwidacji_zamkniety",
            )
        return okres
    okres = nachodzace[0]
    raise NieprawidloweDaneError(
        f"Okres likwidacji od {data.isoformat()} do {koniec.isoformat()} nachodzi na okres „{okres.nazwa}” "
        f"({okres.data_od.isoformat()}–{okres.data_do.isoformat()}). Otwarcie nie zmienia istniejących okresów. "
        "Wpisz otwarcie, gdy ten przedział będzie wolny albo będzie jednym okresem dokładnie od "
        f"{data.isoformat()} do {koniec.isoformat()} (`ksiegi okres lista` pokazuje okresy).",
        kod="likwidacja.okres_nachodzi",
    )


def otworz(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    data_tekst: str,
    podstawa: str,
    koniec_roku_tekst: str | None = None,
    dzis: date | None = None,
) -> WynikOtwarcia:
    """Wpisuje otwarcie likwidacji: skraca okres kończący się dniem przed `data_tekst` do tego
    dnia i zakłada okres likwidacji od tej daty. Zapisy z datą od dnia otwarcia przechodzą do okresu
    likwidacji. Zapisuje też podstawę. Okresu przed otwarciem
    nie zamyka: przeksięgowanie wyniku i pieczęć to osobne polecenie `ksiegi zamknij`.

    `koniec_roku_tekst` (RRRR-MM-DD, pole „Koniec przyjętego roku obrotowego”) jest potrzebny tylko wtedy, gdy okres
    przed otwarciem kończy się dniem przed nim, a zapisy nie pokazują, kiedy zaczyna się przyjęty rok obrotowy;
    bez niego takie otwarcie jest odmową. Okres sięgający dalej ma swój koniec i pole nie jest potrzebne. Data nie może być późniejsza niż `dzis`
    (bez niego dzisiejsza). Odmowy przychodzą przed jakimkolwiek zapisem, a cała operacja idzie w jednej transakcji."""
    _wymagaj_spolki(cfg)
    data = _parsuj_date(data_tekst)
    koniec_roku = None
    if koniec_roku_tekst is not None and koniec_roku_tekst.strip():
        koniec_roku = _parsuj_date(koniec_roku_tekst, "końca przyjętego roku obrotowego")
    _wymagaj_nie_z_przyszlosci(data, dzis if dzis is not None else date.today())
    if not podstawa.strip():
        raise NieprawidloweDaneError(
            "Podaj podstawę otwarcia likwidacji: numer uchwały wspólników albo wpis do KRS. "
            "Program nie przyjmuje otwarcia bez wskazania, skąd wiadomo o jego dacie.",
            kod="likwidacja.brak_podstawy",
        )
    dzien_przed = data - timedelta(days=1)

    with operacja(conn, kontekst), transakcja(conn):
        otwarta = stan(conn)
        if otwarta is not None:
            raise NieprawidloweDaneError(
                f"Spółka ma już otwartą likwidację od {otwarta.data_otwarcia.isoformat()}. "
                "Druga likwidacja nie ma podstawy: wykreślenie z KRS kończy podmiot.",
                kod="likwidacja.juz_otwarta",
            )
        okres = ksiegi_model.okres_dla_daty(conn, dzien_przed)
        if okres is None:
            raise NieprawidloweDaneError(
                f"Dzień {dzien_przed.isoformat()} (ostatni przed otwarciem) nie należy do żadnego "
                "okresu obrotowego. Program nie zakłada okresu za właściciela: otwórz okres "
                "obejmujący ten dzień (`ksiegi okres otworz`).",
                kod="likwidacja.brak_okresu",
            )
        if okres.status == "zamkniety" and okres.data_do != dzien_przed:
            raise NieprawidloweDaneError(
                f"Okres „{okres.nazwa}” ({okres.data_od.isoformat()}–{okres.data_do.isoformat()}) "
                f"jest zamknięty i obejmuje dzień {dzien_przed.isoformat()}. Otwarcie likwidacji "
                f"{data.isoformat()} wymaga, żeby okres kończył się dniem przed otwarciem.",
                kod="likwidacja.okres_zamkniety",
            )
        koniec = _koniec_przyjetego_roku(conn, okres, data, koniec_roku)
        nachodzace = [o for o in ksiegi_model.okresy_nachodzace(conn, data, koniec) if o.id != okres.id]
        okres_likwidacji_istniejacy = _okres_likwidacji_istniejacy(nachodzace, data, koniec)
        if okres.data_do > dzien_przed:
            _wymagaj_zapisow_do_konca(conn, okres, koniec)
            conn.execute("UPDATE okres_obrotowy SET data_do = ? WHERE id = ?", (dzien_przed.isoformat(), okres.id))
            dziennik.zapisz(
                conn,
                operacja="skrocenie_okresu_obrotowego",
                encja="okres_obrotowy",
                encja_id=okres.id,
                dane_przed={"data_do": okres.data_do.isoformat()},
                dane_po={"data_do": dzien_przed.isoformat(), "powod": "otwarcie likwidacji"},
            )

        if okres_likwidacji_istniejacy is None:
            nazwa_likwidacji = f"Likwidacja od {data.strftime('%d.%m.%Y')} do {koniec.strftime('%d.%m.%Y')}"
            okres_likwidacji_id = ksiegi_model.otworz_okres(
                conn, nazwa=nazwa_likwidacji, data_od=data, data_do=koniec, zamkniecie_znane=True
            )
        else:
            nazwa_likwidacji = okres_likwidacji_istniejacy.nazwa
            okres_likwidacji_id = okres_likwidacji_istniejacy.id
        przeniesione = _przenies_zapisy(conn, z_okresu=okres.id, do_okresu=okres_likwidacji_id, od=data)
        likwidacja_id = wymagany_lastrowid(
            conn.execute(
                # `entity_id` podaje się od razu: trigger uzupełniający go po wstawieniu zmieniłby
                # wiersz, a trigger blokujący zmiany otwarcia odrzuciłby ten zapis.
                "INSERT INTO likwidacja (entity_id, data_otwarcia, podstawa, okres_przed_id, okres_id) "
                "VALUES (COALESCE((SELECT entity_id FROM podmiot), ''), ?, ?, ?, ?)",
                (data.isoformat(), podstawa.strip(), okres.id, okres_likwidacji_id),
            )
        )
        dziennik.zapisz(
            conn,
            operacja="otwarcie_likwidacji",
            encja="likwidacja",
            encja_id=likwidacja_id,
            dane_po={
                "data_otwarcia": data.isoformat(),
                "podstawa": podstawa.strip(),
                "ostatni_dzien_okresu_przed": dzien_przed.isoformat(),
                "okres_przed": okres.nazwa,
                "okres_likwidacji": nazwa_likwidacji,
                "przeniesione_dekrety": przeniesione,
                "koniec_przyjetego_roku": koniec.isoformat(),
            },
        )
        okres_przed_id = okres.id
        okres_przed_nazwa = okres.nazwa
        okres_przed_zamkniety = okres.status == "zamkniety"

    return WynikOtwarcia(
        likwidacja_id=likwidacja_id,
        data_otwarcia=data,
        ostatni_dzien_okresu_przed=dzien_przed,
        okres_przed_id=okres_przed_id,
        okres_przed_nazwa=okres_przed_nazwa,
        okres_przed_zamkniety=okres_przed_zamkniety,
        okres_likwidacji_nazwa=nazwa_likwidacji,
        koniec_okresu_likwidacji=koniec,
        przeniesione_dekrety=przeniesione,
    )


def _wymagaj_ogloszenie_nie_z_przyszlosci(data: date, dzis: date) -> None:
    if data > dzis:
        raise NieprawidloweDaneError(
            f"Ogłoszenie z {data.isoformat()} jest późniejsze niż dziś ({dzis.isoformat()}). "
            "Wpisuje się je dopiero po ukazaniu się ogłoszenia.",
            kod="likwidacja.ogloszenie_z_przyszlosci",
        )


def wpisz_ogloszenie(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    kontekst: Kontekst,
    *,
    data_tekst: str,
    dzis: date | None = None,
) -> WynikOgloszenia:
    """Wpisuje datę ogłoszenia o otwarciu likwidacji i wezwaniu wierzycieli (KSH art. 279).

    Wymaga otwartej likwidacji i daty nie wcześniejszej niż dzień otwarcia. Data nie może być
    późniejsza niż `dzis` (bez niego dzisiejsza). Wpisuje się ją raz: od niej liczy się podział
    majątku, więc zmiana w wierszu byłaby cichą zmianą terminu."""
    _wymagaj_spolki(cfg)
    data = _parsuj_date(data_tekst, "ogłoszenia o otwarciu likwidacji")
    _wymagaj_ogloszenie_nie_z_przyszlosci(data, dzis if dzis is not None else date.today())

    with operacja(conn, kontekst), transakcja(conn):
        otwarta = stan(conn)
        if otwarta is None:
            raise NieprawidloweDaneError(
                "Nie ma otwartej likwidacji, do której można wpisać ogłoszenie. Najpierw wpisz otwarcie "
                "(`ksiegi likwidacja otworz`), a potem datę ogłoszenia.",
                kod="likwidacja.brak_otwarcia",
            )
        if otwarta.data_ogloszenia is not None:
            raise NieprawidloweDaneError(
                f"Ogłoszenie o otwarciu likwidacji jest już wpisane z dniem {otwarta.data_ogloszenia.isoformat()}. "
                "Wpisanej daty nie poprawia się w wierszu, bo ta data wyznacza najwcześniejszy podział majątku.",
                kod="likwidacja.ogloszenie_wpisane",
            )
        if data < otwarta.data_otwarcia:
            raise NieprawidloweDaneError(
                f"Ogłoszenie z {data.isoformat()} wypada przed otwarciem likwidacji z "
                f"{otwarta.data_otwarcia.isoformat()}. Ogłoszenie ukazuje się po otwarciu (KSH art. 279), "
                "wpisz jego właściwy dzień.",
                kod="likwidacja.ogloszenie_przed_otwarciem",
            )
        podzial = podzial_najwczesniej(data)
        conn.execute(
            "UPDATE likwidacja SET data_ogloszenia = ? WHERE id = ?", (data.isoformat(), otwarta.id)
        )
        dziennik.zapisz(
            conn,
            operacja="ogloszenie_likwidacji",
            encja="likwidacja",
            encja_id=otwarta.id,
            dane_po={
                "data_ogloszenia": data.isoformat(),
                "podzial_najwczesniej": podzial.isoformat(),
            },
        )

    return WynikOgloszenia(likwidacja_id=otwarta.id, data_ogloszenia=data, podzial_najwczesniej=podzial)

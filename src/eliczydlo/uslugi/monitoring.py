"""Kalendarz roczny publikacji, od których program zależy, i potwierdzenia
ich przeglądu.

Czujka przepisów (GitHub Actions, `src/scripts/sprawdz_przepisy.py`) pilnuje
ŚWIATA: zgłasza nowelizacje i nowości w Dzienniku Ustaw. Ten moduł pilnuje
REJESTRU: roczne publikacje mają swoje terminy (rozporządzenie o minimalnym
wynagrodzeniu do 15 września, obwieszczenie o kwocie zdrowotnej do końca
grudnia), a ich brak widać wyłącznie tu, na instancji użytkownika.

Pozycja skrzynki pracy pojawia się od dnia alarmu publikacji, gdy rejestr
reguł nie zna wartości na rok, do którego program ją potrzebuje. Dopóki okno
publikacji trwa, jest to „ostrzeżenie"; po jego końcu „brak". Od dnia odmowy
program liczy bez tej wartości, więc pozycja mówi już, że program odmawia.

Program NICZEGO tu nie pobiera z sieci: czyta tylko rejestr reguł i tabelę
potwierdzeń (migracja 0064). Potwierdzenie przeglądu ucisza pozycję do dnia
odmowy, a potem pozycja wraca. Rok następny dostaje własny identyfikator, więc
potwierdzenie ucisza wyłącznie rok, którego dotyczyło.

Kalendarz prowadzi publikacje zasilające KLUCZE REJESTRU. Spółka dostaje tylko klucze
oznaczone `wspolny` (minimalne wynagrodzenie, które czyta lista płac), a klucz kwoty zdrowotnej
dotyczy osoby fizycznej i spółki nie dotyczy. Kwoty ZUS składkowe, progi ryczałtu, 30-krotność i wskaźnik
waloryzacji nie mają klucza w rejestrze, więc ich braku ten moduł nie widzi:
pilnuje ich czujka i karty gotowości roku (`podatki.stawki.gotowosc_roku`)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi import ksiegi_dokumenty
from eliczydlo.uslugi.wejscie import operacja

__all__ = [
    "Brak",
    "BrakujacyKlucz",
    "KALENDARZ",
    "PREFIKS_POZYCJI",
    "Publikacja",
    "StanPublikacji",
    "braki",
    "naprawa_braku",
    "potwierdz",
    "raport_kalendarza",
    "stan_kalendarza",
    "tytul_braku",
    "zdanie_braku",
]

#: Przedrostek identyfikatora pozycji skrzynki (kształt `rodzaj:…`) i zarazem
#: początek identyfikatora potwierdzenia w tabeli `monitoring_potwierdzenia`.
PREFIKS_POZYCJI = "monitoring:"

#: Operacja dziennika zdarzeń dla potwierdzenia przeglądu.
OPERACJA_POTWIERDZENIA = "monitoring_potwierdzony"


@dataclass(frozen=True)
class KluczPublikacji:
    """Jeden klucz rejestru, którego brak ta publikacja potrafi zamknąć.

    `odmowa` to (miesiąc, dzień) w roku NASTĘPNYM po roku publikacji: od
    tego dnia program odmawia liczenia z braku tej wartości."""

    klucz: str
    odmowa: tuple[int, int]
    co: str
    #: Czy klucz czyta też lista płac spółki (wspólny tor, `skrzynka._KLUCZE_WSPOLNE`).
    #: Spółka dostaje w kalendarzu tylko takie klucze; reszta jest torem osoby fizycznej.
    wspolny: bool = False


@dataclass(frozen=True)
class Publikacja:
    """Jedna roczna publikacja: okno, w którym się zwykle ukazuje, dzień
    alarmu, przepis wyznaczający termin i klucze rejestru, które zasila."""

    identyfikator: str
    nazwa_krotka: str
    nazwa: str
    #: (miesiąc, dzień) początku i końca okna w roku publikacji.
    od: tuple[int, int]
    do: tuple[int, int]
    #: (miesiąc, dzień) w roku publikacji, od którego pozycja pojawia się, gdy
    #: rejestr nie zna wartości. Zwykle dzień po `do`; obwieszczenie alarmuje
    #: przed końcem okna, żeby program ostrzegł, zanim zacznie odmawiać.
    alarm: tuple[int, int]
    #: Podstawa prawna terminu i data ogłoszenia, z której wynika okno.
    przepis_terminu: str
    klucze: tuple[KluczPublikacji, ...]


KALENDARZ: tuple[Publikacja, ...] = (
    Publikacja(
        identyfikator="rozporzadzenie-minimalne-wynagrodzenie",
        nazwa_krotka="rozporządzenie o minimalnym wynagrodzeniu",
        nazwa=(
            "rozporządzenie Rady Ministrów w sprawie wysokości minimalnego "
            "wynagrodzenia za pracę oraz wysokości minimalnej stawki "
            "godzinowej"
        ),
        od=(9, 1),
        do=(9, 15),
        alarm=(9, 16),
        przepis_terminu=(
            "art. 2 ust. 5 ustawy z 10.10.2002 r. o minimalnym wynagrodzeniu "
            "za pracę (Dz.U. 2002 nr 200 poz. 1679): ogłoszenie do 15 "
            "września roku poprzedzającego (promulgacje 2022-2026: 15.09, "
            "15.09, 13.09, 15.09, 15.09). Te same klucze składki zdrowotnej "
            "ogłasza też ZUS w komunikacie (art. 81 ust. 2 ustawy o "
            "świadczeniach opieki zdrowotnej, t.j. Dz.U. 2025 poz. 1461); "
            "ustawa nie wiąże go z datą, więc osobnej pozycji dla komunikatu "
            "nie ma"
        ),
        klucze=(
            KluczPublikacji(
                klucz=rejestr_regul.MINIMALNE_WYNAGRODZENIE,
                odmowa=(1, 1),
                co="progu odsetek za zwłokę w ZUS oraz liczenia list płac",
                wspolny=True,
            ),
            KluczPublikacji(
                klucz=rejestr_regul.PODSTAWA_MINIMALNA_SKLADKI_ZDROWOTNEJ,
                odmowa=(2, 1),
                co="minimalnej podstawy wymiaru składki zdrowotnej",
            ),
            KluczPublikacji(
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_MINIMUM,
                odmowa=(2, 1),
                co="minimalnej składki zdrowotnej",
            ),
        ),
    ),
    Publikacja(
        identyfikator="obwieszczenie-kwota-zdrowotna",
        nazwa_krotka="obwieszczenie o kwocie zdrowotnej",
        nazwa=(
            "obwieszczenie Ministra Finansów w sprawie wysokości kwoty "
            "składki na ubezpieczenie zdrowotne zaliczanej do kosztów "
            "uzyskania przychodów lub odliczanej od dochodu"
        ),
        od=(11, 1),
        do=(12, 31),
        alarm=(12, 1),
        przepis_terminu=(
            "art. 30c ust. 2c ustawy o PIT (t.j. Dz.U. 2026 poz. 592): "
            "ogłoszenie do końca roku poprzedzającego (2027: M.P. 2026 poz. "
            "1163 z dnia 16.11.2026, ogł. 20.11.2026; 2026: M.P. 2025 poz. "
            "1274 z dnia 12.12.2025, ogł. 17.12.2025)"
        ),
        klucze=(
            KluczPublikacji(
                klucz=rejestr_regul.SKLADKA_ZDROWOTNA_LIMIT_ODLICZENIA_ROCZNY,
                odmowa=(1, 1),
                co="rocznego limitu odliczenia składki zdrowotnej",
            ),
        ),
    ),
)


@dataclass(frozen=True)
class BrakujacyKlucz:
    """Klucz rejestru, którego program nie zna na dzień odmowy."""

    klucz: str
    #: Dzień, od którego program odmówi liczenia z braku tej wartości.
    odmowa: date
    co: str


@dataclass(frozen=True)
class Brak:
    """Pozycja kalendarza widoczna w skrzynce: publikacja nie nadeszła, a rejestr
    nie zna jej wartości. Stan "ostrzezenie" albo "brak"."""

    #: Kształt `monitoring:<publikacja>:<rok_graniczny>` — identyfikator
    #: pozycji skrzynki i potwierdzenia.
    identyfikator: str
    publikacja: Publikacja
    #: Rok publikacji, którego alarm już nastąpił (wartości potrzebne są na
    #: rok następny).
    rok_graniczny: int
    brakujace: tuple[BrakujacyKlucz, ...]
    stan: str

    @property
    def termin_odmowy(self) -> date:
        """Najwcześniejszy dzień, od którego program odmówi — termin
        pozycji skrzynki, po którym lista się sortuje."""
        return min(k.odmowa for k in self.brakujace)


@dataclass(frozen=True)
class StanPublikacji:
    """Stan JEDNEJ publikacji kalendarza na zadany dzień — dla wydruku
    `monitoring stan` i dla odmowy `potwierdz`."""

    identyfikator: str
    publikacja: Publikacja
    rok_graniczny: int
    #: "ok": rejestr zna wartości na rok odmowy. "ostrzezenie": nie zna, okno
    #: jeszcze trwa. "brak": nie zna, okno minęło albo program już odmawia.
    #: "potwierdzony": nie zna, przegląd potwierdzono, a dzień odmowy jeszcze
    #: nie nastąpił (pozycji w skrzynce nie ma).
    stan: str
    brakujace: tuple[BrakujacyKlucz, ...]
    #: Data potwierdzenia przeglądu, jeśli był; zostaje także po dniu odmowy.
    potwierdzone_ts: str | None
    #: Najwcześniejszy dzień odmowy spośród brakujących kluczy; None, gdy nic
    #: nie brakuje.
    termin_odmowy: date | None


def _dzis() -> date:
    """Dzień kalendarzowy, gdy `potwierdz` dostaje go bez jawnej wartości.
    Jedyne miejsce, które czyta zegar: testy podmieniają tę funkcję, a nie
    nazwę `date` w module."""
    return date.today()


def _rok_graniczny(dzisiaj: date, alarm: tuple[int, int]) -> int:
    """Rok publikacji, której dzień alarmu ostatnio nastąpił.

    Wymiar kalendarzowy, nie „rok bieżący": alarm rozporządzenia na rok Y
    przypada 16 września roku Y, więc 15 września jeszcze pytamy o rok
    poprzedni. Obwieszczenie alarmuje 1 grudnia, więc od tego dnia pytamy o
    rok bieżący, a 30 listopada jeszcze o poprzedni."""
    miesiac, dzien = alarm
    if dzisiaj >= date(dzisiaj.year, miesiac, dzien):
        return dzisiaj.year
    return dzisiaj.year - 1


def _znane_klucze(na_dzien: date) -> frozenset[str]:
    """Klucze rejestru z wartością obowiązywającą `na_dzien` — ten sam
    `REGULY`, którym program liczy, więc zestarzeć się nie może."""
    return frozenset(
        s.klucz for s in rejestr_regul.inwentarz(na_dzien) if s.znana
    )


def _potwierdzone(conn: sqlite3.Connection) -> dict[str, str]:
    """Identyfikator -> data potwierdzenia, dla deduplikacji pozycji."""
    wiersze = conn.execute(
        "SELECT identyfikator, potwierdzone_ts FROM monitoring_potwierdzenia"
    ).fetchall()
    return {str(w[0]): str(w[1]) for w in wiersze}


def stan_kalendarza(
    conn: sqlite3.Connection, *, cfg: Konfiguracja, dzisiaj: date | None = None
) -> tuple[StanPublikacji, ...]:
    """Stan CAŁEGO kalendarza: każda publikacja z jednym ze stanów.

    Spółka dostaje tylko publikacje z kluczami wspólnymi z listą płac (`KluczPublikacji.wspolny`);
    reszta nie dotyczy jej toru, więc publikacja bez takiego klucza nie ma u niej stanu. Publikacje
    "ok" i "potwierdzony" nie dają pozycji skrzynki, ale wydruk stanu bez nich udawałby, że
    kalendarz jest krótszy."""
    dzisiaj = _dzis() if dzisiaj is None else dzisiaj
    spolka = ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg)
    potwierdzone = _potwierdzone(conn)
    wynik: list[StanPublikacji] = []
    for pub in KALENDARZ:
        klucze = tuple(k for k in pub.klucze if k.wspolny or not spolka)
        if not klucze:
            continue
        rok = _rok_graniczny(dzisiaj, pub.alarm)
        identyfikator = f"{PREFIKS_POZYCJI}{pub.identyfikator}:{rok}"
        # Każdy klucz sprawdzany w swój dzień odmowy: publikacja może zasilać
        # klucze o różnych terminach, a znane na jeden dzień nie znaczy znane
        # na drugi.
        brakujace = tuple(
            BrakujacyKlucz(
                klucz=k.klucz, odmowa=date(rok + 1, *k.odmowa), co=k.co
            )
            for k in klucze
            if k.klucz not in _znane_klucze(date(rok + 1, *k.odmowa))
        )
        if not brakujace:
            wynik.append(
                StanPublikacji(
                    identyfikator=identyfikator,
                    publikacja=pub,
                    rok_graniczny=rok,
                    stan="ok",
                    brakujace=(),
                    potwierdzone_ts=None,
                    termin_odmowy=None,
                )
            )
            continue
        termin = min(k.odmowa for k in brakujace)
        ts = potwierdzone.get(identyfikator)
        if ts is not None and dzisiaj < termin:
            stan = "potwierdzony"
        elif dzisiaj <= date(rok, *pub.do):
            stan = "ostrzezenie"
        else:
            stan = "brak"
        wynik.append(
            StanPublikacji(
                identyfikator=identyfikator,
                publikacja=pub,
                rok_graniczny=rok,
                stan=stan,
                brakujace=brakujace,
                potwierdzone_ts=ts,
                termin_odmowy=termin,
            )
        )
    return tuple(wynik)


def braki(
    conn: sqlite3.Connection, *, cfg: Konfiguracja, dzisiaj: date
) -> tuple[Brak, ...]:
    """Pozycje skrzynki pracy: ostrzeżenia i braki, których nikt nie potwierdził
    przed dniem odmowy."""
    return tuple(
        Brak(
            identyfikator=s.identyfikator,
            publikacja=s.publikacja,
            rok_graniczny=s.rok_graniczny,
            brakujace=s.brakujace,
            stan=s.stan,
        )
        for s in stan_kalendarza(conn, cfg=cfg, dzisiaj=dzisiaj)
        if s.stan in ("ostrzezenie", "brak")
    )


def _data_odmowy_napis(dzien: date) -> str:
    return dzien.strftime("%d.%m.%Y")


def _skutek(brak: Brak, dzisiaj: date) -> str:
    """„program odmówi X od D" przed dniem odmowy, „program już odmawia X od D"
    po nim: zdanie nie może czytać przeszłej daty jako przyszłej."""
    czesci = []
    for k in brak.brakujace:
        czasownik = "już odmawia" if k.odmowa <= dzisiaj else "odmówi"
        czesci.append(f"program {czasownik} {k.co} od {_data_odmowy_napis(k.odmowa)}")
    return " oraz ".join(czesci)


def tytul_braku(brak: Brak) -> str:
    rok_odmowy = brak.brakujace[0].odmowa.year
    if brak.stan == "ostrzezenie":
        return f"Ostrzeżenie: {brak.publikacja.nazwa_krotka} na {rok_odmowy} r."
    return f"Brak publikacji: {brak.publikacja.nazwa_krotka} na {rok_odmowy} r."


def zdanie_braku(brak: Brak, dzisiaj: date) -> str:
    """Zdanie o skutku i zdanie o podstawie terminu. W oknie publikacji zamiast
    twierdzenia o braku mówi, do kiedy okno trwa i co się stanie po nim."""
    if brak.stan == "ostrzezenie":
        koniec = _data_odmowy_napis(date(brak.rok_graniczny, *brak.publikacja.do))
        return (
            f"Okno publikacji trwa do {koniec}, a rejestr reguł nie zna jej "
            f"wartości na {brak.rok_graniczny + 1} r. Jeśli publikacja nie "
            f"nadejdzie, {_skutek(brak, dzisiaj)}. Podstawa terminu: "
            f"{brak.publikacja.przepis_terminu}."
        )
    return (
        "Oczekiwana publikacja nie nadeszła po dacie granicznej, a rejestr "
        f"reguł nie zna jej wartości: {_skutek(brak, dzisiaj)}. Podstawa "
        f"terminu: {brak.publikacja.przepis_terminu}."
    )


def naprawa_braku(brak: Brak, dzisiaj: date) -> str:
    """Czym pozycję zdjąć: reguła w rejestrze (program liczy dalej) albo, dopóki
    program jeszcze nie odmawia, potwierdzenie przeglądu (człowiek przyjął do
    wiadomości). Po dniu odmowy potwierdzenie już nie działa, więc go nie podaje."""
    regula = "Zaktualizuj program do nowszej wersji, która zawiera stawki na ten rok"
    if dzisiaj >= brak.termin_odmowy:
        return regula
    return (
        f"{regula} albo potwierdź przegląd: python -m eliczydlo monitoring "
        f"potwierdz --pozycja {brak.identyfikator}"
    )


def potwierdz(
    conn: sqlite3.Connection,
    identyfikator: str,
    *,
    cfg: Konfiguracja,
    dzisiaj: date | None = None,
    kontekst: Kontekst,
) -> int:
    """Potwierdzenie przeglądu JEDNEJ pozycji kalendarza.

    Odmowa, gdy pozycja dziś nie jest w skrzynce: rok bez okna, rok z regułami w
    rejestrze, publikacja poza torem tej formy, przegląd już potwierdzony albo dzień odmowy, od którego
    potwierdzenie nie działa. Bez tej odmowy `potwierdz` z dowolnym napisem
    uciszałby przyszłe lata, których nikt jeszcze nie przejrzał. Ślad przeglądu
    zostaje w dzienniku zdarzeń."""
    dzien = dzisiaj if dzisiaj is not None else _dzis()
    with operacja(conn, kontekst), transakcja(conn):
        # Stan liczony w tej samej transakcji co INSERT: gdyby odczyt był przed
        # BEGIN IMMEDIATE, drugie połączenie mogłoby potwierdzić tę pozycję
        # wężej, a UNIQUE dałby `IntegrityError` zamiast odmowy domenowej.
        stan = {
            s.identyfikator: s
            for s in stan_kalendarza(conn, cfg=cfg, dzisiaj=dzien)
        }
        biezacy = stan.get(identyfikator)
        termin = biezacy.termin_odmowy if biezacy is not None else None
        if (
            biezacy is None
            or biezacy.stan not in ("ostrzezenie", "brak")
            or biezacy.potwierdzone_ts is not None
            or termin is None
            or dzien >= termin
        ):
            raise NieprawidloweDaneError(
                f"Pozycja {identyfikator} nie jest dziś w skrzynce: rok bez okna, "
                "rok już znany rejestrowi, publikacja poza torem tej formy, "
                "przegląd już potwierdzony albo dzień odmowy.",
                kod="monitoring.pozycja_nieaktualna",
            )
        kursor = conn.execute(
            "INSERT INTO monitoring_potwierdzenia (identyfikator) VALUES (?)",
            (identyfikator,),
        )
        wiersz_id = int(kursor.lastrowid or 0)
        dziennik.zapisz(
            conn,
            operacja=OPERACJA_POTWIERDZENIA,
            encja="monitoring_potwierdzenia",
            encja_id=wiersz_id,
            dane_po={"identyfikator": identyfikator},
        )
    return wiersz_id


def raport_kalendarza(
    conn: sqlite3.Connection, *, cfg: Konfiguracja, dzisiaj: date | None = None
) -> tuple[str, ...]:
    """Gotowe wiersze `monitoring stan` — każdy stan ma własną treść, bo
    „ok" bez uzasadnienia wyglądałoby jak ozdobnik."""
    dzisiaj = _dzis() if dzisiaj is None else dzisiaj
    wiersze = [f"Kalendarz publikacji na dzień {dzisiaj.isoformat()}"]
    if ksiegi_dokumenty.prowadzi_ksiegi_handlowe(cfg):
        wiersze.append(
            "Spółka: w kalendarzu tylko publikacje, które czyta lista płac; "
            "obwieszczenie o kwocie zdrowotnej dotyczy osoby fizycznej."
        )
    for s in stan_kalendarza(conn, cfg=cfg, dzisiaj=dzisiaj):
        granica = date(s.rok_graniczny, *s.publikacja.do)
        okno = (
            f"{date(s.rok_graniczny, *s.publikacja.od).strftime('%d.%m')}"
            f"-{granica.strftime('%d.%m.%Y')}"
        )
        if s.stan == "ok":
            rok_odmowy = s.rok_graniczny + 1
            wiersze.append(
                f"[ok]           {s.publikacja.nazwa_krotka} (okno {okno}): "
                f"rejestr zna wartości na {rok_odmowy} r."
            )
        elif s.stan == "potwierdzony":
            wiersze.append(
                f"[potwierdzony] {s.publikacja.nazwa_krotka} "
                f"({s.identyfikator}): brak przyjęty do wiadomości "
                f"{s.potwierdzone_ts}"
            )
        else:
            brak = Brak(
                identyfikator=s.identyfikator,
                publikacja=s.publikacja,
                rok_graniczny=s.rok_graniczny,
                brakujace=s.brakujace,
                stan=s.stan,
            )
            etykieta = "[ostrzezenie]  " if s.stan == "ostrzezenie" else "[brak]         "
            wiersze.append(
                f"{etykieta}{s.publikacja.nazwa_krotka} (okno {okno}): "
                + zdanie_braku(brak, dzisiaj)
            )
            wiersze.append(f"               {naprawa_braku(brak, dzisiaj)}")
    return tuple(wiersze)

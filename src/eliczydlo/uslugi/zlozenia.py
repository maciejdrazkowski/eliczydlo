"""Rejestr złożeń — warstwa usług dla wiersza poleceń i dla okna.

Model (`eliczydlo.zlozenia.model`) zna tabelę i nic poza nią. Tutaj
dochodzi to, czego wymaga każda zmiana stanu w tym programie: koperta
kontekstu, transakcja i wpis w dzienniku zdarzeń. Dzięki temu przycisk
w oknie i polecenie `zlozenia dodaj` wołają JEDNĄ funkcję — rozjazd
GUI/CLI nie ma się gdzie wziąć.

Odczyt (`lista`, `zestawienie`) idzie prosto z modelu i celowo nie
zakłada koperty: czytanie niczego nie zmienia, więc nie ma czego
wycofywać ani zapisywać w dzienniku."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

from eliczydlo.bledy import NieprawidloweDaneError, PodatkiError
from eliczydlo.core import dziennik
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.uslugi.wejscie import operacja
from eliczydlo.zlozenia import model
from eliczydlo.zus import kedu
from eliczydlo.zlozenia.model import KANALY, STATUSY, ZRODLA, PozycjaZestawienia, Zlozenie

__all__ = [
    "KANALY",
    "STATUSY",
    "ZRODLA",
    "PozycjaZestawienia",
    "Zlozenie",
    "NieprawidloweDaneError",
    "czy_zlozono",
    "czy_zlozono_bezokresowo_od",
    "lista",
    "odnotuj",
    "sprawdz_ponowne_zlozenie",
    "zmien_status",
    "zestawienie",
]


def dzisiaj() -> date:
    """Dzisiejszy dzień dla odnotowania złożenia. Testy zamrażają tę funkcję, zamiast przesuwać daty."""
    return date.today()


def odnotuj(
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    kanal: str,
    rodzaj: str,
    zlozono: str,
    status: str = "wyslane",
    zrodlo: str = "recznie",
    okres: str | None = None,
    identyfikator: str | None = None,
    kwota: str | None = None,
    sciezka_potwierdzenia: str | None = None,
    uwagi: str | None = None,
    plik_zlozony: Path | None = None,
    sha256_pliku: str | None = None,
    oczekiwany_sha256: str | None = None,
) -> int:
    """Odnotowuje złożenie dokumentu w urzędzie. Zwraca `id` wpisu.

    `plik_zlozony`: plik, który złożono (np. KEDU z `zus dra-kedu`, XML
    PIT-36L). Program sam czyta plik i zapisuje jego SHA-256 (małe litery
    hex) w `sha256_pliku`; skrótu nigdy nie przyjmuje od człowieka.
    Nieistniejący plik to odmowa przed zapisem.

    `sha256_pliku`: skrót policzony przez wołającego z bajtów, które
    faktycznie wysłał (e-Deklaracje: plik mógł się zmienić na dysku w
    czasie odpytywania o UPO). Wyklucza się z `plik_zlozony`; kształt
    sprawdza `model.zapisz`. Nie wystawiaj go w CLI.

    `oczekiwany_sha256`: skrót z wydruku kontrolnego, który widział
    właściciel. Plik na dysku o innym skrócie
    to odmowa `zlozenia.plik_zlozony_zmieniony` przed zapisem: wpis ma wskazywać
    plik, który sprawdzono, a nie nowszy, zapisany w międzyczasie. Skrót
    służy tylko do porównania; w bazie ląduje skrót policzony z bajtów.

    Wpis dziennika powstaje w TEJ SAMEJ transakcji co wiersz rejestru:
    ślad o odnotowaniu, którego nie ma w rejestrze, byłby gorszy niż
    brak śladu."""
    if plik_zlozony is not None and sha256_pliku is not None:
        raise NieprawidloweDaneError(
            "Podaj plik złożony ALBO gotowy skrót SHA-256, nie oba naraz.", kod="zlozenia.zle_dane"
        )
    numer_dokumentu: int | None = None
    if plik_zlozony is not None:
        try:
            tresc = plik_zlozony.read_bytes()
        except OSError as e:
            raise NieprawidloweDaneError(
                f"Nie da się odczytać pliku złożonego {plik_zlozony}: {e}\n"
                "CO ZROBIĆ: wskaż plik, który faktycznie złożono, albo odnotuj "
                "złożenie bez --plik-zlozony.", kod="zlozenia.zle_dane"
            ) from e
        sha256_pliku = hashlib.sha256(tresc).hexdigest()
        if kanal == "zus_dra":
            # Numer z pliku, nie z podpowiedzi: korekta dostaje w rejestrze swoje 02, 03, …
            numer_dokumentu = kedu.numer_deklaracji_z_xml(tresc)
    if oczekiwany_sha256 is not None:
        if plik_zlozony is None:
            raise ValueError("oczekiwany_sha256 bez plik_zlozony: nie ma czego porównać.")
        if sha256_pliku != oczekiwany_sha256.lower():
            raise NieprawidloweDaneError(
                f"Plik {plik_zlozony} ma inny SHA-256 niż plik z wydruku kontrolnego: "
                "zapisano go od tego czasu na nowo. Wpis nie powstał. Wygeneruj plik "
                "jeszcze raz, sprawdź wydruk i odnotuj złożenie pliku, który zaimportowano.", kod="zlozenia.plik_zlozony_zmieniony"
            )
    model.sprawdz_zlozono(zlozono)
    if date.fromisoformat(zlozono[:10]) > dzisiaj():
        raise NieprawidloweDaneError(
            f"Data złożenia {zlozono!r} jest z przyszłości: złożenia nie odnotowuje się przed dniem, w którym nastąpiło.\n"
            "CO ZROBIĆ: przepisz datę z potwierdzenia urzędu.", kod="zlozenia.zle_dane"
        )
    with operacja(conn, kontekst):
        with transakcja(conn):
            id_wpisu = model.zapisz(
                conn,
                kanal=kanal,
                rodzaj=rodzaj,
                zlozono=zlozono,
                status=status,
                zrodlo=zrodlo,
                okres=okres,
                identyfikator=identyfikator,
                kwota=kwota,
                sciezka_potwierdzenia=sciezka_potwierdzenia,
                uwagi=uwagi,
                sha256_pliku=sha256_pliku,
                numer_dokumentu=numer_dokumentu,
            )
            dziennik.zapisz(
                conn,
                "zlozenie_odnotowane",
                "zlozenie",
                dane_po={
                    "kanal": kanal,
                    "rodzaj": rodzaj,
                    "okres": okres,
                    "identyfikator": identyfikator,
                    "kwota": kwota,
                    "zlozono": zlozono,
                    "status": status,
                    "zrodlo": zrodlo,
                    "sha256_pliku": sha256_pliku,
                },
                encja_id=id_wpisu,
            )
            return id_wpisu


def uzupelnij_sciezke_potwierdzenia(
    conn: sqlite3.Connection, *, kontekst: Kontekst, id_wpisu: int, sciezka: str
) -> None:
    """Dopisuje ścieżkę UPO do wpisu, który jej nie ma (np. wpis z ręcznego odnotowania albo po przerwaniu
    wysyłki). Zmiana i wpis w dzienniku idą w jednej transakcji."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            model.uzupelnij_sciezke_potwierdzenia(conn, id_wpisu=id_wpisu, sciezka=sciezka)
            dziennik.zapisz(
                conn,
                "zlozenie_potwierdzenie_uzupelnione",
                "zlozenie",
                dane_po={"id": id_wpisu, "sciezka_potwierdzenia": sciezka},
                encja_id=id_wpisu,
            )


def zmien_status(
    conn: sqlite3.Connection, *, kontekst: Kontekst, id_wpisu: int, status: str
) -> None:
    """Zmienia stan odnotowanego złożenia (np. `odrzucone` po decyzji urzędu).

    Ta sama funkcja wołana z CLI; zmiana i wpis w dzienniku idą w jednej transakcji."""
    with operacja(conn, kontekst):
        with transakcja(conn):
            model.zmien_status(conn, id_wpisu=id_wpisu, status=status)
            dziennik.zapisz(
                conn,
                "zlozenie_status_zmieniony",
                "zlozenie",
                dane_po={"id": id_wpisu, "status": status},
                encja_id=id_wpisu,
            )


def lista(
    conn: sqlite3.Connection,
    *,
    kanal: str | None = None,
    okres: str | None = None,
) -> tuple[Zlozenie, ...]:
    """Wpisy z tabeli `zlozenie`, najnowsze pierwsze."""
    return model.lista(conn, kanal=kanal, okres=okres)


def zestawienie(
    conn: sqlite3.Connection, *, okres: str | None = None
) -> tuple[PozycjaZestawienia, ...]:
    """Wspólny rejestr: ZUS i pozostałe kanały plus tory JPK i KSeF."""
    return model.zestawienie(conn, okres=okres)


def czy_zlozono(
    conn: sqlite3.Connection, *, kanal: str, rodzaj: str, okres: str
) -> bool:
    """Czy za dany okres jest złożenie nieodrzucone."""
    return model.czy_zlozono(conn, kanal=kanal, rodzaj=rodzaj, okres=okres)


def czy_zlozono_bezokresowo_od(conn: sqlite3.Connection, *, rodzaj: str, od: date) -> bool:
    """Czy dokument bezokresowy (VAT-Z, CEIDG-1) złożono od dnia `od` i nieodrzucono."""
    return model.czy_zlozono_bezokresowo_od(conn, rodzaj=rodzaj, od=od)


def sprawdz_ponowne_zlozenie(
    conn: sqlite3.Connection,
    *,
    warunek: str,
    dokument: str,
    rok: int,
    xml: bytes,
    wydruk: str | None = None,
) -> None:
    """Odmowa zbudowania zeznania za `rok`, gdy jego złożenie jest już odnotowane, a plik ma inną treść.

    Program nie buduje drugiego zeznania pierwotnego po złożeniu i nie rusza złożonego pliku. Ten sam skrót
    przechodzi, bo to ten sam plik. Złożenie bez skrótu nie pozwala rozpoznać pliku, więc odmawia każda treść.
    `wydruk` idzie za tekstem odmowy, żeby właściciel widział nowe kwoty."""
    okres = str(rok)
    if not model.zlozono_warunkiem(conn, warunek, okres):
        return
    skroty = model.sha256_zlozonych(conn, warunek, okres)
    if hashlib.sha256(xml).hexdigest() in skroty:
        return
    tekst = (
        f"{dokument} za {rok} ma odnotowane złożenie, a zbudowany teraz plik jest inny. "
        "Program nie zapisuje drugiego zeznania pierwotnego i nie zmienia złożonego pliku. "
        "Korektę (cel złożenia 2) złóż poza programem."
    )
    if not skroty:
        tekst += (
            " Złożenie odnotowano bez skrótu pliku, więc program nie sprawdzi, czy to ten sam plik, "
            "i nie wydaje go ponownie."
        )
    if wydruk is not None:
        tekst += "\n\n" + wydruk
    raise PodatkiError(tekst, kod="podatki.zeznanie_zlozone")

"""Pomocniki testów (ekrany miesiąca i podatków miesięcznych)."""

from __future__ import annotations

import html
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from eliczydlo.__main__ import main as main_cli
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.podatki import mikrorachunek as podatki_mikrorachunek
from eliczydlo.podatki import wplaty
from eliczydlo.uslugi import rozliczenie
from eliczydlo.uslugi.rozliczenie import PlatnosciMiesiaca, ZobowiazanieDoZaplaty
from tests.conftest import NIP_TESTOWY, kontekst_testowy

OKRES = "2026-09"
TOKEN = "token-fala3-0123456789abcdef"

#: Wiersz sum z przypadku produkcyjnego 11/2026 (dane w `pozycje_z_produkcji`):
#: należne 1224,54 = PIT-36L 105,00 + składka zdrowotna 432,54 + VAT 687,00,
#: zapłacono 687,00 (VAT w całości), zostaje 537,54.
PRODUKCJA_ZDANIE = (
    "Do zapłaty: należne razem 1224,54 zł, zapłacono 687,00 zł, "
    "zostaje do zapłaty 537,54 zł."
)


def tekst_strony(odpowiedz: Any) -> str:
    """Widoczny tekst odpowiedzi: bez znaczników, encje HTML zamienione
    na znaki, białe znaki ściśnięte — do porównań z danymi adaptera."""
    bez_znacznikow = re.sub(r"<[^>]+>", " ", odpowiedz.text)
    sciesniony = re.sub(r"[^\S\u202f]+", " ", html.unescape(bez_znacznikow))
    return re.sub(r" ([:;,.])", lambda trafienie: trafienie.group(1), sciesniony)


def kontekst():
    return kontekst_testowy(reason="test strony")


def uruchom_cli(config: Path, capsys: Any, *argv: str) -> tuple[int, str]:
    """Wiersz poleceń na piaskownicy: `(kod, wyjście)`."""
    capsys.readouterr()
    kod = main_cli(["--config", str(config), *argv])
    return kod, capsys.readouterr().out


def wiersze(conn: Any, zapytanie: str, *parametry: Any) -> list[tuple[Any, ...]]:
    return [tuple(w) for w in conn.execute(zapytanie, parametry).fetchall()]


def liczba_dziennika(conn: Any, operacja: str) -> int:
    return int(conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0])


def zasiej_przychod(
    cfg: Any,
    conn: Any,
    *,
    okres: str = OKRES,
    kwota: str = "1234.56",
    rok_kompletny: bool = False,
    z_remanentem_poczatkowym: bool = True,
) -> None:
    """Jeden wpis przychodu KPiR w okresie (usługa produkcyjna, jak w
    testach integracyjnych) — daje niezerowe wyliczenia miesiąca."""
    from datetime import date, datetime
    from decimal import Decimal
    from unittest import mock

    from eliczydlo.core import zegar
    from eliczydlo.uslugi import jpk as uslugi_jpk
    from eliczydlo.uslugi import kpir as uslugi_kpir

    if z_remanentem_poczatkowym:
        uslugi_kpir.zapisz_remanent_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst(),
            rok=int(okres[:4]),
            data_spisu=date(int(okres[:4]), 1, 1),
            wartosc=Decimal("0"),
        )
    uslugi_kpir.zaksieguj_przychod_i_eksportuj(
        cfg,
        conn,
        kontekst=kontekst(),
        rok=int(okres[:4]),
        miesiac=okres,
        data_zdarzenia=date(int(okres[:4]), int(okres[5:7]), 1),
        nip_kontrahenta="1111111111",
        nazwa_kontrahenta="Gmina Testowa",
        opis="Usługa testowa",
        kwota_netto=Decimal(kwota),
        nip_pracodawcow=[],
        nr_dowodu="FV 1/TEST",
    )
    if rok_kompletny:
        uslugi_kpir.zapisz_remanent_koncowy_i_eksportuj(
            cfg,
            conn,
            kontekst=kontekst(),
            rok=int(okres[:4]),
            data_spisu=date(int(okres[:4]), 12, 31),
            wartosc=Decimal("0"),
        )
        # Firma czynna od przed rokiem, bez deklaracji JPK w programie: P_39 każdego miesiąca to nadwyżka
        # wpisana przez usługę jako zero, a nie domyślne zero. Bez tego zamknięcie miesiąca odmawia przy VAT.
        for miesiac in range(1, 13):
            uslugi_jpk.ustaw_nadwyzke_otwarcia(
                cfg, conn, f"{int(okres[:4])}-{miesiac:02d}", "0", kontekst=kontekst()
            )
        # PIT-36L roczny liczy się dopiero z kompletnego roku: dwanaście miesięcy zamkniętych.
        # Zamknięcie odmawia miesiąca, który jeszcze trwa (`rozliczenie._miesiac_trwa`), a grudzień
        # roku testowego bywa bieżący na zegarze CI. Zamykamy więc przy zegarze programu z początku
        # roku następnego, czyli po końcu każdego miesiąca roku, tak jak w produkcji.
        po_koncu_roku = datetime(int(okres[:4]) + 1, 1, 10, 10, 0).astimezone()
        with mock.patch.object(zegar, "teraz", return_value=po_koncu_roku):
            for miesiac in range(1, 13):
                uslugi_kpir.zamknij_miesiac_i_eksportuj(
                    cfg, conn, f"{int(okres[:4])}-{miesiac:02d}", kontekst=kontekst()
                )


def pozycje_z_produkcji(
    *, zaplacono_pit: Decimal = Decimal("0.00")
) -> tuple[ZobowiazanieDoZaplaty, ...]:
    """Trzy pozycje kroku 6 z produkcji 11/2026 (NIP testowy): PIT-36L 105,00,
    składka zdrowotna 432,54 nieopłacona, VAT 687,00 opłacony w całości.
    Kwoty podane wprost, bo PIT i składkę liczy rejestr reguł; testy sprawdzają
    sumy i wszystkie wyjścia, a nie wyliczenie podatku. `zaplacono_pit` pozwala
    zrobić nadpłatę jednej pozycji."""
    mikro = podatki_mikrorachunek.numer_z_odstepami(NIP_TESTOWY)
    pit_zaplacono = zaplacono_pit
    if pit_zaplacono == 0:
        pit_status = "nieoplacone"
    elif pit_zaplacono >= Decimal("105.00"):
        pit_status = "oplacone"
    else:
        pit_status = "czesciowo"
    return (
        ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_ZALICZKA_PIT,
            nazwa="PIT-36L",
            kwota_tekst="105,00 zł",
            termin="2026-12-21",
            odbiorca="Urząd Skarbowy Bolesławiec",
            rachunek=mikro,
            tytul_przelewu=f"PPL 26M11 / NIP {NIP_TESTOWY}",
            zaplacono_tekst=f"{formatuj_kwote(pit_zaplacono)} zł",
            status=pit_status,  # type: ignore[arg-type]
            kwota=Decimal("105.00"),
            zaplacono=pit_zaplacono,
        ),
        ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_SKLADKA_ZDROWOTNA,
            nazwa="Składka zdrowotna",
            kwota_tekst="432,54 zł",
            termin="2026-12-21",
            odbiorca="",
            rachunek="",
            tytul_przelewu=f"Składka zdrowotna XI 2026, NIP {NIP_TESTOWY}",
            zaplacono_tekst="0,00 zł",
            status="nieoplacone",
            kwota=Decimal("432.54"),
            zaplacono=Decimal("0.00"),
        ),
        ZobowiazanieDoZaplaty(
            rodzaj=wplaty.RODZAJ_VAT,
            nazwa="VAT",
            kwota_tekst="687,00 zł",
            termin="2026-12-25",
            odbiorca="Urząd Skarbowy Bolesławiec",
            rachunek=mikro,
            tytul_przelewu=f"JPK-V7M 26M11 / NIP {NIP_TESTOWY}",
            zaplacono_tekst="687,00 zł",
            status="oplacone",
            kwota=Decimal("687.00"),
            zaplacono=Decimal("687.00"),
        ),
    )


def podmien_platnosci(monkeypatch: Any, pozycje: tuple[ZobowiazanieDoZaplaty, ...]) -> None:
    """Zamiast liczenia z bazy wstawia `pozycje` dla każdego okresu. Usługa
    i wszystkie powłoki (CLI, okno, strona) czytają krok 6 przez
    `uslugi.rozliczenie.platnosci_miesiaca`, więc podmiana obejmuje je wszystkie."""

    def _platnosci(cfg: Any, conn: Any, okres: str, *, dzisiaj: Any = None) -> PlatnosciMiesiaca:
        return PlatnosciMiesiaca(
            okres=okres,
            pozycje=pozycje,
            razem_tekst="",
            zarejestrowano_tekst="",
            pozostalo_tekst="",
            zablokowane=False,
            powod_blokady="",
        )

    monkeypatch.setattr(rozliczenie, "zobowiazania_miesiaca", _platnosci)

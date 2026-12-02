"""Pomocniki testów (ekrany miesiąca i podatków miesięcznych)."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from eliczydlo.__main__ import main as main_cli
from tests.conftest import kontekst_testowy

OKRES = "2026-09"
TOKEN = "token-fala3-0123456789abcdef"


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
    from datetime import date
    from decimal import Decimal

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
        # PIT-36L roczny liczy się dopiero z kompletnego roku: dwanaście miesięcy zamkniętych.
        for miesiac in range(1, 13):
            uslugi_kpir.zamknij_miesiac_i_eksportuj(
                cfg, conn, f"{int(okres[:4])}-{miesiac:02d}", kontekst=kontekst()
            )

"""Eksporty deterministyczne `rejestr_vat_sprzedaz`/`rejestr_vat_zakup` do
`dane/eksport/` — zadanie, ten sam wzorzec co `kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez timestampu
generacji w treści)."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv

_POLA_SPRZEDAZ: tuple[str, ...] = (
    "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
    "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
    "typ_dokumentu",
    "gtu_01", "gtu_02", "gtu_03", "gtu_04", "gtu_05", "gtu_06", "gtu_07",
    "gtu_08", "gtu_09", "gtu_10", "gtu_11", "gtu_12", "gtu_13", "tp",
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22",
)

_POLA_ZAKUP: tuple[str, ...] = (
    "okres", "faktura_zakupu_id", "nr_dostawcy", "nazwa_dostawcy", "dowod_zakupu",
    "data_zakupu", "data_wplywu", "nr_ksef", "off", "dokument_zakupu", "imp",
    "prawo_do_odliczenia", "proporcja_odliczenia", "srodek_trwaly",
    "k_40", "k_41", "k_42", "k_43",
)

#: Kolumny K_xx, które raport kasy (RO) i dokument WEW wypełniają w rejestrze sprzedaży (jak w `jpk.dane`).
_KOLUMNY_K_BEZ_FAKTURY: tuple[str, ...] = ("k_15", "k_16", "k_17", "k_18", "k_19", "k_20")


def _pusty_gdy_none(wartosc: object) -> object:
    return "" if wartosc is None else wartosc


def _eksportuj(wiersze: Sequence[Mapping[str, object]], pola: tuple[str, ...], sciezka: Path) -> Path:
    sciezka.parent.mkdir(parents=True, exist_ok=True)
    with sciezka.open("w", encoding="utf-8", newline="") as f:
        writer = pisarz_csv(f, lineterminator="\n")
        writer.writerow(pola)
        for w in wiersze:
            writer.writerow([_pusty_gdy_none(w[pole]) for pole in pola])
    return sciezka


def _sprzedaz_bez_faktury(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Raporty kasy (RO) i dokumenty WEW, które JPK_V7 wykazuje w sprzedaży bez faktury (`jpk.dane`).
    Ten sam zakres okresu co sprzedaż; WEW bez anulowanych i bez braku VAT, czyli tak jak w JPK.
    Bez nich eksport audytowy podawał mniejszą sumę niż złożony JPK."""
    conn.row_factory = sqlite3.Row
    wiersze: list[dict[str, object]] = []
    for w in conn.execute(
        f"SELECT * FROM rejestr_vat_raport_kasy WHERE okres {warunek_okresu} ORDER BY id", (parametr,)
    ).fetchall():
        wiersze.append(
            {pole: None for pole in _POLA_SPRZEDAZ}
            | {
                "okres": w["okres"],
                "nr_kontrahenta": "BRAK",
                "nazwa_kontrahenta": "BRAK",
                "dowod_sprzedazy": w["dowod_sprzedazy"],
                "data_wystawienia": w["data_raportu"],
                "typ_dokumentu": "RO",
                "tp": 0,
            }
            | {k: w[k] for k in _KOLUMNY_K_BEZ_FAKTURY}
        )
    for w in conn.execute(
        f"SELECT * FROM rejestr_vat_wewnetrzny WHERE okres {warunek_okresu} "
        "AND anulowany_powod IS NULL AND powod_braku_vat IS NULL ORDER BY id",
        (parametr,),
    ).fetchall():
        wiersze.append(
            {pole: None for pole in _POLA_SPRZEDAZ}
            | {
                "okres": w["okres"],
                "nr_kontrahenta": "BRAK",
                "nazwa_kontrahenta": w["nazwa_odbiorcy"],
                "dowod_sprzedazy": w["dowod_sprzedazy"],
                "data_wystawienia": w["data_zdarzenia"],
                "typ_dokumentu": "WEW",
                "tp": 0,
            }
            | {k: w[k] for k in _KOLUMNY_K_BEZ_FAKTURY}
        )
    # WDT z przemieszczenia wchodzi do K_21 w JPK (`jpk.dane`), więc eksport sprzedaży niesie go tak samo.
    for w in conn.execute(
        f"SELECT * FROM rejestr_vat_przemieszczenie WHERE okres {warunek_okresu} "
        "AND rodzaj = 'wdt' AND anulowany_powod IS NULL ORDER BY id",
        (parametr,),
    ).fetchall():
        wiersze.append(
            {pole: None for pole in _POLA_SPRZEDAZ}
            | {
                "okres": w["okres"],
                "nr_kontrahenta": "BRAK",
                "nazwa_kontrahenta": f"Przemieszczenie własnego towaru do {w['kraj']}",
                "dowod_sprzedazy": w["dowod_sprzedazy"],
                "data_wystawienia": w["data_przemieszczenia"],
                "typ_dokumentu": "WEW",
                "tp": 0,
                "k_21": w["k_21"],
            }
        )
    return wiersze


def _sprzedaz_z_faktur(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    conn.row_factory = sqlite3.Row
    return [
        dict(w)
        for w in conn.execute(
            f"SELECT * FROM rejestr_vat_sprzedaz WHERE okres {warunek_okresu} ORDER BY okres, faktura_sprzedazy_id",
            (parametr,),
        ).fetchall()
    ]


def _sprzedaz_razem(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Faktury, potem RO i WEW tego samego okresu. Sortowanie po okresie jest stabilne, więc
    dopisane wiersze stoją za fakturami miesiąca, a bez nich wynik jest jak dotąd."""
    wiersze = _sprzedaz_z_faktur(conn, warunek_okresu, parametr) + _sprzedaz_bez_faktury(
        conn, warunek_okresu, parametr
    )
    return sorted(wiersze, key=lambda w: str(w["okres"]))


def eksportuj_sprzedaz(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    return _eksportuj(_sprzedaz_razem(conn, "LIKE ?", f"{rok}-%"), _POLA_SPRZEDAZ, sciezka)


def eksportuj_sprzedaz_okres(conn: sqlite3.Connection, okres: str, sciezka: Path) -> Path:
    """Jeden miesiąc (`okres` = `RRRR-MM`) — teka dla księgowej.
    Kolumny i porządek identyczne jak w eksportzie rocznym."""
    return _eksportuj(_sprzedaz_razem(conn, "= ?", okres), _POLA_SPRZEDAZ, sciezka)


def _zakup_z_przemieszczen(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """WNT z przemieszczenia z prawem do odliczenia, tak jak w JPK (K_42/K_43 po stronie zakupu). Wnt bez
    prawa (`brak`) i anulowany nie wchodzi, bo JPK go nie wykazuje."""
    conn.row_factory = sqlite3.Row
    return [
        {pole: None for pole in _POLA_ZAKUP}
        | {
            "okres": w["okres"],
            "nr_dostawcy": "BRAK",
            "nazwa_dostawcy": f"Przemieszczenie własnego towaru z {w['kraj']}",
            "dowod_zakupu": w["dowod_sprzedazy"],
            "data_zakupu": w["data_przemieszczenia"],
            "prawo_do_odliczenia": w["prawo_do_odliczenia"],
            "proporcja_odliczenia": w["proporcja_odliczenia"],
            "k_42": w["k_42"],
            "k_43": w["k_43"],
        }
        for w in conn.execute(
            f"SELECT * FROM rejestr_vat_przemieszczenie WHERE okres {warunek_okresu} "
            "AND rodzaj = 'wnt' AND anulowany_powod IS NULL "
            "AND prawo_do_odliczenia IN ('pelne', 'czesciowe') ORDER BY id",
            (parametr,),
        ).fetchall()
    ]


def _zakup_razem(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Faktury zakupu, potem WNT z przemieszczenia tego samego okresu. Sortowanie po okresie jest stabilne."""
    conn.row_factory = sqlite3.Row
    faktury = [
        dict(w)
        for w in conn.execute(
            f"SELECT * FROM rejestr_vat_zakup WHERE okres {warunek_okresu} ORDER BY okres, faktura_zakupu_id",
            (parametr,),
        ).fetchall()
    ]
    wiersze = faktury + _zakup_z_przemieszczen(conn, warunek_okresu, parametr)
    return sorted(wiersze, key=lambda w: str(w["okres"]))


def eksportuj_zakup(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    return _eksportuj(_zakup_razem(conn, "LIKE ?", f"{rok}-%"), _POLA_ZAKUP, sciezka)


def eksportuj_zakup_okres(conn: sqlite3.Connection, okres: str, sciezka: Path) -> Path:
    """Jeden miesiąc (`okres` = `RRRR-MM`) — teka dla księgowej."""
    return _eksportuj(_zakup_razem(conn, "= ?", okres), _POLA_ZAKUP, sciezka)


def eksportuj_wszystko(conn: sqlite3.Connection, katalog_eksport: Path, rok: int) -> list[Path]:
    return [
        eksportuj_sprzedaz(conn, rok, katalog_eksport / f"rejestr-vat-sprzedaz-{rok}.csv"),
        eksportuj_zakup(conn, rok, katalog_eksport / f"rejestr-vat-zakup-{rok}.csv"),
    ]

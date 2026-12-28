"""Eksporty deterministyczne `rejestr_vat_sprzedaz`/`rejestr_vat_zakup` do
`dane/eksport/` — zadanie, ten sam wzorzec co `kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez timestampu
generacji w treści)."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv
from eliczydlo.rejestr_vat import nabycie as rv_nabycie

_POLA_SPRZEDAZ: tuple[str, ...] = (
    "okres", "faktura_sprzedazy_id", "nr_kontrahenta", "nazwa_kontrahenta",
    "dowod_sprzedazy", "data_wystawienia", "data_sprzedazy", "nr_ksef", "off",
    "typ_dokumentu",
    "gtu_01", "gtu_02", "gtu_03", "gtu_04", "gtu_05", "gtu_06", "gtu_07",
    "gtu_08", "gtu_09", "gtu_10", "gtu_11", "gtu_12", "gtu_13", "tp",
    "k_10", "k_11", "k_12", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20",
    "k_21", "k_22", "k_23", "k_24", "k_25", "k_26", "k_27", "k_28", "k_29", "k_30", "k_31", "k_32",
)

_POLA_ZAKUP: tuple[str, ...] = (
    "okres", "faktura_zakupu_id", "nr_dostawcy", "nazwa_dostawcy", "dowod_zakupu",
    "data_zakupu", "data_wplywu", "nr_ksef", "off", "dokument_zakupu", "imp",
    "prawo_do_odliczenia", "proporcja_odliczenia", "srodek_trwaly",
    "k_40", "k_41", "k_42", "k_43",
)

#: Kolumny K_xx, które dokument WEW wypełnia w rejestrze sprzedaży (jak w `jpk.dane`).
_KOLUMNY_K_BEZ_FAKTURY: tuple[str, ...] = ("k_15", "k_16", "k_17", "k_18", "k_19", "k_20")
#: Kolumny K_xx raportu kasy (RO): zwolniona (K_10) i 0 % (K_13) jak w `jpk.dane` (migracja 0494).
_KOLUMNY_RAPORTU_KASY: tuple[str, ...] = ("k_10", "k_13", "k_15", "k_16", "k_17", "k_18", "k_19", "k_20")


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
            | {k: w[k] for k in _KOLUMNY_RAPORTU_KASY}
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
    return wiersze


#: Najdalszy odstęp między okresem powstania obowiązku WDT z przemieszczenia a okresem, w którym dostawa wypada ze
#: stawką krajową: okres następny po następnym (art. 42 ust. 12 pkt 2 ustawy o VAT). To samo okno czyta
#: `rejestr_vat.nabycie.wywoz_przemieszczen_do_okresu`, które dla okresu bierze obowiązki od `okres - 5`.
_OKNO_WYWOZU_MIESIECY = 5


def _okres_po(okres: str, miesiecy: int) -> str:
    indeks = int(okres[:4]) * 12 + int(okres[5:7]) - 1 + miesiecy
    return f"{indeks // 12:04d}-{indeks % 12 + 1:02d}"


def _okresy_roku(rok: int) -> list[str]:
    return [f"{rok}-{miesiac:02d}" for miesiac in range(1, 13)]


def _wdt_przemieszczen_w_okresie(conn: sqlite3.Connection, okres: str) -> list[dict[str, object]]:
    """WDT z przemieszczeń wykazane w `okres` tak jak w `jpk.dane`: ta sama funkcja, z tą samą metodą każdego
    wiersza (z jego okresu obowiązku). Pole K_21 niesie dostawę z dowodem w terminie, a K_15 do K_20 dostawę ze stawką
    krajową w późniejszym okresie. Odmowy (WDT bez stawki krajowej) nie wchodzą, tak jak nie wchodzą do JPK."""
    wiersze, _odmowy = rv_nabycie.wywoz_przemieszczen_do_okresu(conn, okres)
    return [
        {pole: None for pole in _POLA_SPRZEDAZ}
        | {
            "okres": okres,
            "nr_kontrahenta": "BRAK",
            "nazwa_kontrahenta": f"Przemieszczenie własnego towaru do {p['kraj']}",
            "dowod_sprzedazy": p["dowod_sprzedazy"],
            "data_wystawienia": p["data_przemieszczenia"],
            "typ_dokumentu": "WEW",
            "tp": 0,
        }
        | kwoty
        for p, kwoty in wiersze
    ]


def _sprzedaz_wdt_przemieszczen(conn: sqlite3.Connection, okresy: Sequence[str]) -> list[dict[str, object]]:
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        wiersze.extend(_wdt_przemieszczen_w_okresie(conn, okres))
    return wiersze


def lata_wdt_przemieszczen(conn: sqlite3.Connection) -> set[int]:
    """Lata, w których eksport sprzedaży niesie WDT z przemieszczenia. Dostawa bez dowodu wykazuje się ze stawką
    krajową w okresie późniejszym niż obowiązek (dwa miesiące, a przy kwartale następny kwartał), więc sprawdzają
    się okresy od obowiązku do `_OKNO_WYWOZU_MIESIECY` miesięcy po nim. Rok liczy się tylko wtedy, gdy funkcja wykazania
    daje w nim choć jedną pozycję, więc nie powstaje pusty plik."""
    obowiazki = conn.execute(
        "SELECT DISTINCT okres FROM rejestr_vat_przemieszczenie WHERE rodzaj = 'wdt' AND anulowany_powod IS NULL"
    ).fetchall()
    kandydaci = {_okres_po(o[0], n) for o in obowiazki for n in range(_OKNO_WYWOZU_MIESIECY + 1)}
    return {int(okres[:4]) for okres in kandydaci if _wdt_przemieszczen_w_okresie(conn, okres)}


def _sprzedaz_wnt_przemieszczen(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """WNT z przemieszczeń, które JPK wykazuje w sprzedaży (`jpk.dane`): K_23 i K_24. Anulowane wyłączone, tak jak w JPK."""
    conn.row_factory = sqlite3.Row
    return [
        {pole: None for pole in _POLA_SPRZEDAZ}
        | {
            "okres": p["okres"],
            "nr_kontrahenta": "BRAK",
            "nazwa_kontrahenta": f"Przemieszczenie własnego towaru z {p['kraj']}",
            "dowod_sprzedazy": p["dowod_sprzedazy"],
            "data_wystawienia": p["data_przemieszczenia"],
            "typ_dokumentu": "WEW",
            "tp": 0,
            "k_23": p["k_23"],
            "k_24": p["k_24"],
        }
        for p in conn.execute(
            f"SELECT * FROM rejestr_vat_przemieszczenie WHERE okres {warunek_okresu} "
            "AND rodzaj = 'wnt' AND anulowany_powod IS NULL ORDER BY id",
            (parametr,),
        ).fetchall()
    ]


def _wiersz_z_polami(pola: Sequence[str], wiersz: sqlite3.Row) -> dict[str, object]:
    """Wiersz rejestru z kompletem kolumn eksportu: pole, którego tabela nie ma, zostaje puste."""
    wynik: dict[str, object] = {pole: None for pole in pola}
    wynik.update(dict(wiersz))
    return wynik


def _sprzedaz_z_faktur(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Wiersze sprzedaży z rejestru, bez faktur odrzuconych w KSeF (jak `jpk.dane.zbierz`)."""
    conn.row_factory = sqlite3.Row
    return [
        _wiersz_z_polami(_POLA_SPRZEDAZ, w)
        for w in conn.execute(
            "SELECT r.* FROM rejestr_vat_sprzedaz r "
            "LEFT JOIN faktura_sprzedazy f ON f.id = r.faktura_sprzedazy_id "
            f"WHERE r.okres {warunek_okresu} AND (f.status IS NULL OR f.status <> 'odrzucona') "
            "ORDER BY r.okres, r.faktura_sprzedazy_id",
            (parametr,),
        ).fetchall()
    ]


def _sprzedaz_import_art17_nabycia(conn: sqlite3.Connection, okresy: Sequence[str]) -> list[dict[str, object]]:
    """Import usług, dostawy art. 17 i nabycia (WNT, import towarów) w sprzedaży, tak jak w JPK (`jpk.dane`).
    Wycofane wiersze odpadają tak samo jak w JPK (`anulowany_powod IS NULL`)."""
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        for w in conn.execute(
            "SELECT * FROM rejestr_vat_import_uslug WHERE okres = ? AND anulowany_powod IS NULL ORDER BY faktura_zakupu_id",
            (okres,),
        ).fetchall():
            wiersze.append(
                {pole: None for pole in _POLA_SPRZEDAZ}
                | {
                    "okres": okres,
                    "nr_kontrahenta": w["nr_kontrahenta"],
                    "nazwa_kontrahenta": w["nazwa_kontrahenta"],
                    "dowod_sprzedazy": w["dowod_sprzedazy"],
                    "data_wystawienia": w["data_wystawienia"],
                    "data_sprzedazy": w["data_sprzedazy"],
                    "off": None,
                    "typ_dokumentu": None,
                    "tp": 0,
                    "k_27": w["k_27"],
                    "k_28": w["k_28"],
                    "k_29": w["k_29"],
                    "k_30": w["k_30"],
                }
            )
        for w in conn.execute(
            "SELECT * FROM rejestr_vat_dostawa_art17 WHERE okres = ? AND anulowany_powod IS NULL ORDER BY faktura_zakupu_id",
            (okres,),
        ).fetchall():
            wiersze.append(
                {pole: None for pole in _POLA_SPRZEDAZ}
                | {
                    "okres": okres,
                    "nr_kontrahenta": w["nr_kontrahenta"],
                    "nazwa_kontrahenta": w["nazwa_kontrahenta"],
                    "dowod_sprzedazy": w["dowod_sprzedazy"],
                    "data_wystawienia": w["data_wystawienia"],
                    "data_sprzedazy": w["data_sprzedazy"],
                    "tp": 0,
                    "k_31": w["k_31"],
                    "k_32": w["k_32"],
                }
            )
    return wiersze


def _sprzedaz_nabycia_towarow(conn: sqlite3.Connection, okresy: Sequence[str]) -> list[dict[str, object]]:
    """Nabycia WNT i import towarów (art. 33a) po stronie sprzedaży: K_23/K_24 albo K_25/K_26, zgrupowane jak w JPK
    (`rv_nabycie.zgrupuj_dokumenty`). Wycofane nabycie nie wchodzi (`wiersze_okresu`)."""
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        for n in rv_nabycie.zgrupuj_dokumenty(rv_nabycie.wiersze_okresu(conn, okres)):
            kwoty = (
                {"k_23": n.netto_pln, "k_24": n.podatek_pln}
                if n.rodzaj == "WNT"
                else {"k_25": n.netto_pln, "k_26": n.podatek_pln}
            )
            wiersze.append(
                {pole: None for pole in _POLA_SPRZEDAZ}
                | {
                    "okres": okres,
                    "nr_kontrahenta": n.nr_kontrahenta,
                    "nazwa_kontrahenta": n.nazwa_kontrahenta,
                    "dowod_sprzedazy": n.dowod,
                    "data_wystawienia": n.data_wystawienia,
                    "tp": 0,
                }
                | kwoty
            )
    return wiersze


def _sprzedaz_razem(
    conn: sqlite3.Connection, okresy: Sequence[str], warunek_okresu: str, parametr: str
) -> list[dict[str, object]]:
    """Faktury, potem RO i WEW, WDT z przemieszczeń wykazane w `okresy` i WNT z przemieszczeń tego samego okresu.
    Sortowanie po okresie jest stabilne, więc wiersze jednego okresu stoją w kolejności tych grup."""
    wiersze = (
        _sprzedaz_z_faktur(conn, warunek_okresu, parametr)
        + _sprzedaz_bez_faktury(conn, warunek_okresu, parametr)
        + _sprzedaz_wdt_przemieszczen(conn, okresy)
        + _sprzedaz_wnt_przemieszczen(conn, warunek_okresu, parametr)
        + _sprzedaz_import_art17_nabycia(conn, okresy)
        + _sprzedaz_nabycia_towarow(conn, okresy)
    )
    return sorted(wiersze, key=lambda w: str(w["okres"]))


def eksportuj_sprzedaz(conn: sqlite3.Connection, rok: int, sciezka: Path) -> Path:
    return _eksportuj(_sprzedaz_razem(conn, _okresy_roku(rok), "LIKE ?", f"{rok}-%"), _POLA_SPRZEDAZ, sciezka)


def eksportuj_sprzedaz_okres(conn: sqlite3.Connection, okres: str, sciezka: Path) -> Path:
    """Jeden miesiąc (`okres` = `RRRR-MM`) — teka dla księgowej.
    Kolumny i porządek identyczne jak w eksportzie rocznym."""
    return _eksportuj(_sprzedaz_razem(conn, [okres], "= ?", okres), _POLA_SPRZEDAZ, sciezka)


def _zakup_przemieszczen(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """WNT z przemieszczeń z prawem do odliczenia, które JPK wykazuje w zakupie (`jpk.dane`): K_42 i K_43."""
    conn.row_factory = sqlite3.Row
    wiersze: list[dict[str, object]] = []
    for p in conn.execute(
        f"SELECT * FROM rejestr_vat_przemieszczenie WHERE okres {warunek_okresu} AND rodzaj = 'wnt' "
        "AND prawo_do_odliczenia IN ('pelne', 'czesciowe') AND anulowany_powod IS NULL ORDER BY id",
        (parametr,),
    ).fetchall():
        wiersze.append(
            {pole: None for pole in _POLA_ZAKUP}
            | {
                "okres": p["okres"],
                "nr_dostawcy": "BRAK",
                "nazwa_dostawcy": f"Przemieszczenie własnego towaru z {p['kraj']}",
                "dowod_zakupu": p["dowod_sprzedazy"],
                "data_zakupu": p["data_przemieszczenia"],
                "dokument_zakupu": "WEW",
                "prawo_do_odliczenia": p["prawo_do_odliczenia"],
                "proporcja_odliczenia": p["proporcja_odliczenia"],
                "k_42": p["k_42"],
                "k_43": p["k_43"],
            }
        )
    return wiersze


def _zakup_nabyc_towarow(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Nabycia WNT i import towarów z prawem do odliczenia po stronie zakupu: K_40/K_41 albo K_42/K_43 według środka
    trwałego. Pomija nabycie bez VAT do odliczenia (prawo `brak`), tak jak `jpk.dane`; odmowy `nabycie_bez_*` zostają
    w JPK, a CSV ich nie przerywa."""
    okresy = [parametr] if warunek_okresu == "= ?" else [f"{parametr[:4]}-{m:02d}" for m in range(1, 13)]
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        wiersze_zakupu = tuple(
            w for w in rv_nabycie.wiersze_okresu(conn, okres) if w.vat_do_odliczenia_pln is not None
        )
        for n in rv_nabycie.zgrupuj_dokumenty(wiersze_zakupu, wedlug_srodka_trwalego=True):
            if n.srodek_trwaly is None or n.vat_do_odliczenia_pln is None:
                continue
            kwoty = (
                {"k_40": n.netto_pln, "k_41": n.vat_do_odliczenia_pln}
                if n.srodek_trwaly
                else {"k_42": n.netto_pln, "k_43": n.vat_do_odliczenia_pln}
            )
            wiersze.append(
                {pole: None for pole in _POLA_ZAKUP}
                | {
                    "okres": okres,
                    "nr_dostawcy": n.nr_kontrahenta,
                    "nazwa_dostawcy": n.nazwa_kontrahenta,
                    "dowod_zakupu": n.dowod,
                    "data_zakupu": n.data_wystawienia,
                    "imp": 1 if n.rodzaj == "IMP" else 0,
                    "srodek_trwaly": 1 if n.srodek_trwaly else 0,
                }
                | kwoty
            )
    return wiersze


def _zakup_razem(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[dict[str, object]]:
    """Faktury zakupu, potem WNT z przemieszczeń tego samego okresu, sortowane po okresie jak sprzedaż. Wiersz
    wycofanej dostawy z art. 17 nie wchodzi, tak jak do JPK."""
    conn.row_factory = sqlite3.Row
    faktury = [
        _wiersz_z_polami(_POLA_ZAKUP, w)
        for w in conn.execute(
            f"SELECT * FROM rejestr_vat_zakup WHERE anulowany_powod IS NULL AND okres {warunek_okresu} "
            "ORDER BY okres, faktura_zakupu_id",
            (parametr,),
        ).fetchall()
    ]
    wiersze = faktury + _zakup_przemieszczen(conn, warunek_okresu, parametr) + _zakup_nabyc_towarow(conn, warunek_okresu, parametr)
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

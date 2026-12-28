"""Eksporty deterministyczne `rejestr_vat_sprzedaz`/`rejestr_vat_zakup` do
`dane/eksport/` — zadanie, ten sam wzorzec co `kpir.eksport`
(jawne `ORDER BY`, `lineterminator="\\n"`, bez timestampu
generacji w treści)."""

from __future__ import annotations

import io
import sqlite3
from decimal import ROUND_HALF_UP, Decimal
from collections.abc import Mapping, Sequence
from pathlib import Path

from eliczydlo.core.pliki import pisarz_csv, zapisz_atomowo
from eliczydlo.jpk import dane as jpk_dane
from eliczydlo.jpk.dane import WierszSprzedazy, WierszZakupu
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
    bufor = io.StringIO(newline="")
    writer = pisarz_csv(bufor, lineterminator="\n")
    writer.writerow(pola)
    for w in wiersze:
        writer.writerow([_pusty_gdy_none(w[pole]) for pole in pola])
    zapisz_atomowo(sciezka, bufor.getvalue().encode("utf-8"))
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


def _grosz(kwota: Decimal) -> str:
    return str(kwota.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _wiersz_sprzedazy_zrodla(w: WierszSprzedazy) -> dict[str, object]:
    """Wiersz JPK (`jpk.dane.WierszSprzedazy`) jako wiersz CSV: te same kwoty, numer kontrahenta i dowód."""
    wiersz: dict[str, object] = {pole: None for pole in _POLA_SPRZEDAZ}
    wiersz["nr_kontrahenta"] = w.nr_kontrahenta
    wiersz["nazwa_kontrahenta"] = w.nazwa_kontrahenta
    wiersz["dowod_sprzedazy"] = w.dowod_sprzedazy
    wiersz["data_wystawienia"] = w.data_wystawienia
    wiersz["data_sprzedazy"] = w.data_sprzedazy
    wiersz["typ_dokumentu"] = w.typ_dokumentu
    wiersz["tp"] = 1 if w.tp else 0
    for k, v in w.kwoty.items():
        wiersz[k] = _grosz(v)
    return wiersz


def _wiersz_zakupu_zrodla(w: WierszZakupu, okres: str) -> dict[str, object]:
    """Wiersz zakupu JPK (`jpk.dane.WierszZakupu`) jako wiersz CSV: K_40–K_43 z tych samych kwot."""
    wiersz: dict[str, object] = {pole: None for pole in _POLA_ZAKUP}
    wiersz["okres"] = okres
    wiersz["nr_dostawcy"] = w.nr_dostawcy
    wiersz["nazwa_dostawcy"] = w.nazwa_dostawcy
    wiersz["dowod_zakupu"] = w.dowod_zakupu
    wiersz["data_zakupu"] = w.data_zakupu
    wiersz["data_wplywu"] = w.data_wplywu
    wiersz["nr_ksef"] = w.nr_ksef
    wiersz["dokument_zakupu"] = w.dokument_zakupu
    wiersz["imp"] = 1 if w.imp else 0
    wiersz["srodek_trwaly"] = 1 if w.srodek_trwaly else 0
    for k, v in w.kwoty.items():
        wiersz[k] = _grosz(v)
    return wiersz


def _sprzedaz_zrodla_jpk(conn: sqlite3.Connection, okresy: Sequence[str]) -> list[dict[str, object]]:
    """Import usług, art. 17 i nabycia WNT/import towarów w sprzedaży: te same wiersze co JPK, z jego funkcji."""
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        for w in jpk_dane.wiersze_sprzedazy_zrodel(conn, okres):
            wiersz = _wiersz_sprzedazy_zrodla(w)
            wiersz["okres"] = okres
            wiersze.append(wiersz)
    return wiersze


def _zakup_zrodla_jpk(conn: sqlite3.Connection, okresy: Sequence[str]) -> list[dict[str, object]]:
    """Nabycia WNT/import towarów z prawem do odliczenia w zakupie: te same wiersze co JPK, bez odmowy."""
    wiersze: list[dict[str, object]] = []
    for okres in okresy:
        for w in jpk_dane.wiersze_zakupu_nabyc(conn, okres):
            wiersze.append(_wiersz_zakupu_zrodla(w, okres))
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
        + _sprzedaz_zrodla_jpk(conn, okresy)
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


def _okresy_z_warunku(conn: sqlite3.Connection, warunek_okresu: str, parametr: str) -> list[str]:
    """Okresy objęte warunkiem eksportu: jeden miesiąc (`= ?`) albo wszystkie miesiące roku (`LIKE ?`)."""
    if warunek_okresu == "= ?":
        return [parametr]
    rok = parametr[:4]
    return [f"{rok}-{m:02d}" for m in range(1, 13)]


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
    wiersze = faktury + _zakup_przemieszczen(conn, warunek_okresu, parametr) + _zakup_zrodla_jpk(conn, _okresy_z_warunku(conn, warunek_okresu, parametr))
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

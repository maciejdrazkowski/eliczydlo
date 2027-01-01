"""Dowód przeniesienia na fikcyjnych bazach.

Każdy punkt „Przyjęcie” z kroku FF-6a ma osobny test, a wartości oczekiwane są przepisane z opisu.
Zepsute przeniesienie każdego rodzaju daje dokładnie jedną niezgodność tego rodzaju.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from eliczydlo.przeniesienie.dowod import DowodTabeli, RoznicaKomorki, Suma, dowod, skrot_tabeli
from eliczydlo.przeniesienie.opis import Kontrola, OpisModulu, OpisTabeli, TypKolumny
from eliczydlo.silnik.kwoty import Zaokraglenie, zaokraglij

MAPA = "CREATE TABLE przeniesienie_id (stara_tabela TEXT, stare_id TEXT, nowa_tabela TEXT, nowe_id INTEGER);"

STARA_EKW = "CREATE TABLE ekwiwalent_urlopu_listy (id INTEGER PRIMARY KEY, podstawa_miesieczna TEXT, kwota TEXT);"
NOWA_EKW = (
    "CREATE TABLE lista_plac_ekwiwalent (id INTEGER PRIMARY KEY, podstawa_gr INTEGER, w_tym_kwota_gr INTEGER);"
    + MAPA
)
ODTWORZENIE_EKW = (
    "SELECT e.id, kwota_tekst(e.podstawa_gr) AS podstawa_miesieczna, "
    "kwota_tekst(e.w_tym_kwota_gr) AS kwota FROM lista_plac_ekwiwalent e"
)
KONTROLE_EKW = (
    Kontrola(
        "podstawa",
        ("ekwiwalent_urlopu_listy.podstawa_miesieczna",),
        "SELECT SUM(grosze(podstawa_miesieczna)) FROM ekwiwalent_urlopu_listy",
        "SELECT SUM(podstawa_gr) FROM lista_plac_ekwiwalent",
    ),
    Kontrola(
        "kwota",
        ("ekwiwalent_urlopu_listy.kwota",),
        "SELECT SUM(grosze(kwota)) FROM ekwiwalent_urlopu_listy",
        "SELECT SUM(w_tym_kwota_gr) FROM lista_plac_ekwiwalent",
    ),
)

STARA_FAK = "CREATE TABLE faktura_vat (id INTEGER PRIMARY KEY, netto TEXT, vat TEXT);"
NOWA_FAK = "CREATE TABLE faktura_kwoty (id INTEGER PRIMARY KEY, netto_gr INTEGER, vat_gr INTEGER);" + MAPA
# Zamiana netto z VAT przy ładowaniu i przy odtworzeniu: komórki się zgadzają, suma netto nie.
ODTWORZENIE_FAK = (
    "SELECT f.id, kwota_tekst(f.vat_gr) AS netto, kwota_tekst(f.netto_gr) AS vat FROM faktura_kwoty f"
)
KONTROLE_FAK = (
    Kontrola(
        "netto",
        ("faktura_vat.netto",),
        "SELECT SUM(grosze(netto)) FROM faktura_vat",
        "SELECT SUM(netto_gr) FROM faktura_kwoty",
    ),
    Kontrola(
        "vat",
        ("faktura_vat.vat",),
        "SELECT SUM(grosze(vat)) FROM faktura_vat",
        "SELECT SUM(vat_gr) FROM faktura_kwoty",
    ),
)


def _opis(
    stara: str,
    nowa: str,
    kolumny: dict[str, TypKolumny],
    odtworzenie: str,
    kontrole: tuple[Kontrola, ...],
) -> OpisModulu:
    tabela = OpisTabeli(
        stara=stara,
        nowe=(nowa,),
        klucz=("id",),
        odtworzenie=odtworzenie,
        kolumny=kolumny,
        chwile={},
    )
    return OpisModulu(tabele=(tabela,), kontrole=kontrole, blokady_cofniecia=())


OPIS_FAK = _opis(
    "faktura_vat",
    "faktura_kwoty",
    {"id": TypKolumny.CALKOWITA, "netto": TypKolumny.KWOTA, "vat": TypKolumny.KWOTA},
    ODTWORZENIE_FAK,
    KONTROLE_FAK,
)


def _baza(plik: Path, schemat: str, dane: Iterable[tuple[str, tuple[object, ...]]]) -> Path:
    with closing(sqlite3.connect(plik)) as conn:
        conn.executescript(schemat)
        for tabela, wartosci in dane:
            znaki = ", ".join("?" * len(wartosci))
            conn.execute(f"INSERT INTO {tabela} VALUES ({znaki})", wartosci)
        conn.commit()
    return plik


def _dowod_ekwiwalent(
    tmp_path: Path,
    stare: list[tuple[object, ...]],
    nowe: list[tuple[object, ...]],
    mapa: list[tuple[object, ...]],
    odtworzenie: str = ODTWORZENIE_EKW,
) -> DowodTabeli:
    kopia = _baza(
        tmp_path / "stara.sqlite",
        STARA_EKW,
        [("ekwiwalent_urlopu_listy", w) for w in stare],
    )
    nowa = _baza(
        tmp_path / "nowa.sqlite",
        NOWA_EKW,
        [("lista_plac_ekwiwalent", w) for w in nowe] + [("przeniesienie_id", m) for m in mapa],
    )
    opis = _opis(
        "ekwiwalent_urlopu_listy",
        "lista_plac_ekwiwalent",
        {"id": TypKolumny.CALKOWITA, "podstawa_miesieczna": TypKolumny.KWOTA, "kwota": TypKolumny.KWOTA},
        odtworzenie,
        KONTROLE_EKW,
    )
    (wynik,) = dowod(kopia, nowa, (opis,))
    return wynik


MAPA_1 = [("ekwiwalent_urlopu_listy", "1", "lista_plac_ekwiwalent", 1)]
STARA_1 = [(1, "36000.00", "1384.62")]


def test_ekwiwalent_zgodny_ma_sumy_36000_i_1384_62_po_obu_stronach(tmp_path: Path) -> None:
    wynik = _dowod_ekwiwalent(tmp_path, STARA_1, [(1, 3600000, 138462)], MAPA_1)

    assert wynik == DowodTabeli(
        "ekwiwalent_urlopu_listy",
        1,
        1,
        (Suma("podstawa", "36000.00", "36000.00"), Suma("kwota", "1384.62", "1384.62")),
        (),
    )


def test_rachunek_ekwiwalentu_36000_razy_stawka_zaokragla_do_1384_62() -> None:
    # Rachunek z opisu FF: 36000 × 0,0384615385 = 1384,615386 zł, od połowy do grosza. Dowód dostaje wartość zapisaną.
    assert zaokraglij(Decimal("36000") * Decimal("0.0384615385"), Zaokraglenie.GROSZ_OD_POLOWY) == Decimal("1384.62")


def test_ekwiwalent_138463_gr_daje_jedna_roznice_1384_62_wobec_1384_63(tmp_path: Path) -> None:
    wynik = _dowod_ekwiwalent(tmp_path, STARA_1, [(1, 3600000, 138463)], MAPA_1)

    assert wynik.roznice == (RoznicaKomorki("ekwiwalent_urlopu_listy", "1", "kwota", "1384.62", "1384.63"),)
    assert Suma("kwota", "1384.62", "1384.63") in wynik.sumy


def test_netto_i_vat_zamienione_po_obu_stronach_pokazuje_kontrola_netto(tmp_path: Path) -> None:
    kopia = _baza(tmp_path / "stara.sqlite", STARA_FAK, [("faktura_vat", (1, "600.00", "138.00"))])
    # Przy ładowaniu netto i VAT zamieniono miejscami, a odtworzenie zamienia je z powrotem.
    nowa = _baza(
        tmp_path / "nowa.sqlite",
        NOWA_FAK,
        [("faktura_kwoty", (1, 13800, 60000)), ("przeniesienie_id", ("faktura_vat", "1", "faktura_kwoty", 1))],
    )
    (wynik,) = dowod(kopia, nowa, (OPIS_FAK,))

    assert wynik.roznice == ()
    assert wynik.sumy == (Suma("netto", "600.00", "138.00"), Suma("vat", "138.00", "600.00"))


def test_dodatkowy_nowy_wiersz_bez_wpisu_w_mapie_to_jedna_niezgodnosc(tmp_path: Path) -> None:
    wynik = _dowod_ekwiwalent(
        tmp_path,
        STARA_1,
        [(1, 3600000, 138462), (2, 100000, 20000)],
        MAPA_1,
    )

    assert wynik.roznice == (
        RoznicaKomorki("ekwiwalent_urlopu_listy", "2", "*", "brak przed migracją", "wiersz w lista_plac_ekwiwalent"),
    )


def test_stary_wiersz_bez_wpisu_w_mapie_to_jedna_niezgodnosc(tmp_path: Path) -> None:
    wynik = _dowod_ekwiwalent(
        tmp_path,
        [(1, "36000.00", "1384.62"), (2, "50.00", "5.00")],
        [(1, 3600000, 138462)],
        MAPA_1,
    )

    assert wynik.roznice == (
        RoznicaKomorki("ekwiwalent_urlopu_listy", "2", "*", "wiersz", "brak wpisu w przeniesienie_id"),
    )


def test_zgubiony_wiersz_z_wpisem_w_mapie_to_jedna_niezgodnosc(tmp_path: Path) -> None:
    wynik = _dowod_ekwiwalent(tmp_path, STARA_1, [], MAPA_1)

    assert wynik.roznice == (RoznicaKomorki("ekwiwalent_urlopu_listy", "1", "*", "wiersz", "brak w odtworzeniu"),)


def test_odtworzenie_z_dwoma_wierszami_tego_samego_klucza_to_jedna_niezgodnosc(tmp_path: Path) -> None:
    dwa_razy = f"{ODTWORZENIE_EKW} UNION ALL {ODTWORZENIE_EKW}"
    wynik = _dowod_ekwiwalent(tmp_path, STARA_1, [(1, 3600000, 138462)], MAPA_1, odtworzenie=dwa_razy)

    assert wynik.roznice == (RoznicaKomorki("ekwiwalent_urlopu_listy", "1", "*", "klucz główny", "nie jest unikalny"),)


def test_skrot_tabeli_nie_zalezy_od_kolejnosci_a_zmiana_wartosci_go_zmienia(tmp_path: Path) -> None:
    schemat = "CREATE TABLE t (id INTEGER PRIMARY KEY, kwota TEXT);"
    a = _baza(tmp_path / "a.sqlite", schemat, [("t", (1, "5.00")), ("t", (2, "7.00"))])
    b = _baza(tmp_path / "b.sqlite", schemat, [("t", (2, "7.00")), ("t", (1, "5.00"))])
    c = _baza(tmp_path / "c.sqlite", schemat, [("t", (1, "5.00")), ("t", (2, "7.01"))])

    with closing(sqlite3.connect(a)) as pa, closing(sqlite3.connect(b)) as pb, closing(sqlite3.connect(c)) as pc:
        skrot_a = skrot_tabeli(pa, "t")
        assert skrot_a == skrot_tabeli(pb, "t")
        assert skrot_a != skrot_tabeli(pc, "t")

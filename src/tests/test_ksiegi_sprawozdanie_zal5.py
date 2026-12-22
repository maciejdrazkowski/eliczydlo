"""Załącznik nr 5 w układzie wariantu porównawczego: rok poprzedni, pozycje
zerowe i wiersze „w tym" (art. 47 ust. 1, art. 50 ust. 3, B.V i B.VI).

Scenariusz jest mały i policzony ręcznie. Rok 2026 (zamknięty) ma sprzedaż
1 000 zł netto, usługę obcą 400 zł, wynagrodzenia 2 000 zł i podatek 150 zł,
czyli wynik −1 550 zł. Rok 2027 ma amortyzację 300 zł, wynagrodzenia 2 000 zł,
ubezpieczenia 500 zł (z tego 300 zł na analityce emerytalnej 405.EMER),
wartość sprzedanych towarów 500 zł (konto 730) i podatek 150 zł oraz
pozostałe koszty 80 zł, czyli wynik −3 530 zł.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.bledy import KsiegiError
from eliczydlo.core import config as core_config
from eliczydlo.core import db
from eliczydlo.ksiegi import polityka as ksiegi_polityka
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.ksiegi import eksport as ksiegi_eksport
from eliczydlo.uslugi import inicjacja
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY, kontekst_testowy

_START_2026 = date(2026, 1, 1)
_KONIEC_2026 = date(2026, 12, 31)
_START_2027 = date(2027, 1, 1)
_KONIEC_2027 = date(2027, 12, 31)


def cfg_spolki(tmp_path: Path):
    """Konfiguracja spółki z fixtur: `tmp_path / "spolka"`, tę samą ścieżkę co `_zaloz`."""
    return core_config.wczytaj(sciezka_config=tmp_path / "spolka" / "config.toml")


def _zaloz(tmp_path: Path, konto_emerytalne: str | None):
    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki"),
        nip=NIP_TESTOWY,
        nazwa="Testowa sp. z o.o.",
        data_rozpoczecia=_START_2026,
        forma_prawna="sp_zoo",
    )
    conn = db.polacz(wynik.sciezka_bazy)
    kontekst = kontekst_testowy("przygotowanie ksiąg")
    okres_2026 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2026", data_od=_START_2026, data_do=_KONIEC_2026
    )
    okres_2027 = uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=_START_2027, data_do=_KONIEC_2027
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=_START_2026)
    for analityka in ("405.EMER", "405.INNE"):
        uslugi_ksiegi.dodaj_konto(
            conn,
            kontekst=kontekst,
            numer=analityka,
            nazwa=f"Analityka {analityka}",
            rodzaj="wynikowe",
            typ_salda="Wn",
            obowiazuje_od=_START_2026,
        )
    uslugi_ksiegi.ustal_polityke_rachunkowosci(
        conn,
        kontekst=kontekst,
        obowiazuje_od=_START_2026,
        uchwala_data=date(2025, 12, 15),
        uchwala_oznaczenie="Uchwała nr 1/2025 Zgromadzenia Wspólników",
        zalacznik_sprawozdania="5",
        wariant_rzis="porownawczy",
        odroczony_podatek="pominiety",
        amortyzacja_bilansowa="wlasna",
        prog_istotnosci_rmk=Decimal("500.00"),
        leasing="podatkowy",
        rachunek_przeplywow="pominiety",
        konto_emerytalne=konto_emerytalne,
    )
    uslugi_ksiegi.ustal_osobe_ksiag(conn, kontekst=kontekst, nazwa="Anna Testowa", od=_START_2026)
    uslugi_ksiegi.wprowadz_bilans_otwarcia(
        conn,
        kontekst=kontekst,
        okres_id=okres_2026,
        pozycje=[
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="130", strona="Wn", kwota=Decimal("5000.00")
            ),
            uslugi_ksiegi.PozycjaBilansuOtwarcia(
                konto_numer="800", strona="Ma", kwota=Decimal("5000.00")
            ),
        ],
    )
    # Załącznik nr 5 wymaga zatrudnienia do progów; bez kartoteki płac (brak umów o pracę)
    # sprawozdanie bierze je z oświadczenia, a bez oświadczenia odmawia.
    for okres in (okres_2026, okres_2027):
        uslugi_ksiegi.zapisz_zatrudnienie(
            conn,
            kontekst=kontekst,
            okres_id=okres,
            zatrudnienie=Decimal("3"),
            oswiadczyl="Testowy Kierownik",
            dzien=date(2027, 1, 20),
        )
    return conn, kontekst, okres_2026, okres_2027


def _dekret(conn, kontekst, dzien: date, opis: str, pozycje) -> None:
    uslugi_ksiegi.zaksieguj_dekret(
        conn,
        kontekst=kontekst,
        data_operacji=dzien,
        data_zaksiegowania=dzien,
        opis=opis,
        pozycje=[PozycjaDekretu(konto_numer=k, strona=s, kwota=Decimal(q)) for k, s, q in pozycje],
    )


def _ksieguj_2026(conn, kontekst) -> None:
    _dekret(conn, kontekst, date(2026, 3, 10), "Sprzedaż 2026", [
        ("200", "Wn", "1230.00"), ("700", "Ma", "1000.00"), ("221", "Ma", "230.00"),
    ])
    _dekret(conn, kontekst, date(2026, 4, 5), "Usługa obca 2026", [
        ("402", "Wn", "400.00"), ("222", "Wn", "92.00"), ("210", "Ma", "492.00"),
    ])
    _dekret(conn, kontekst, date(2026, 5, 20), "Wpłata odbiorcy 2026", [
        ("130", "Wn", "1230.00"), ("200", "Ma", "1230.00"),
    ])
    _dekret(conn, kontekst, date(2026, 6, 30), "Wynagrodzenia 2026", [
        ("404", "Wn", "2000.00"), ("130", "Ma", "2000.00"),
    ])
    _dekret(conn, kontekst, date(2026, 6, 30), "Podatek lokalny 2026", [
        ("403", "Wn", "150.00"), ("130", "Ma", "150.00"),
    ])


def _ksieguj_2027(conn, kontekst, *, z_emerytalnym: bool = True) -> None:
    _dekret(conn, kontekst, date(2027, 2, 10), "Amortyzacja 2027", [
        ("400", "Wn", "300.00"), ("130", "Ma", "300.00"),
    ])
    _dekret(conn, kontekst, date(2027, 3, 10), "Wynagrodzenia 2027", [
        ("404", "Wn", "2000.00"), ("130", "Ma", "2000.00"),
    ])
    if z_emerytalnym:
        zus = [
            ("405.EMER", "Wn", "300.00"), ("405.INNE", "Wn", "200.00"),
            ("130", "Ma", "500.00"),
        ]
    else:
        zus = [("405", "Wn", "500.00"), ("130", "Ma", "500.00")]
    _dekret(conn, kontekst, date(2027, 4, 10), "ZUS 2027", zus)
    _dekret(conn, kontekst, date(2027, 5, 10), "Sprzedaż towarów 2027", [
        ("730", "Wn", "500.00"), ("130", "Ma", "500.00"),
    ])
    _dekret(conn, kontekst, date(2027, 6, 30), "Podatki i pozostałe 2027", [
        ("403", "Wn", "150.00"), ("409", "Wn", "80.00"), ("130", "Ma", "230.00"),
    ])


@pytest.fixture
def spolka(tmp_path: Path):
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, "405.EMER")
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst)
    yield conn, okres_2026, okres_2027
    conn.close()


def _rzis(sprawozdanie) -> dict[str, object]:
    return {w.pozycja: w for w in sprawozdanie.rzis}


def test_rok_poprzedni_i_wiersze_w_tym(spolka, tmp_path: Path) -> None:
    """Każda kwota roku bieżącego i poprzedniego ma właściwy wiersz.

    B.V: 500 zł na 405, z tego 300 zł na 405.EMER (wiersz „w tym").
    B.VI: 403 + 409 + 730 = 150 + 80 + 500 = 730 zł; 730 zł w tym jest
    wartością sprzedanych towarów 500 zł. Rok poprzedni B.VI: 150 zł.
    """
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)

    assert sprawozdanie.okres_poprzedni is not None
    assert sprawozdanie.okres_poprzedni.nazwa == "2026"
    rzis = _rzis(sprawozdanie)

    assert rzis["B.I"].kwota == Decimal("300.00")
    assert rzis["B.I"].kwota_poprzedni == Decimal("0")
    assert rzis["B.IV"].kwota == Decimal("2000.00")
    assert rzis["B.IV"].kwota_poprzedni == Decimal("2000.00")
    assert rzis["B.V"].kwota == Decimal("500.00")
    assert rzis["B.V w tym"].tytul == "w tym: emerytalne"
    assert rzis["B.V w tym"].kwota == Decimal("300.00")
    assert rzis["B.VI"].kwota == Decimal("730.00")
    assert rzis["B.VI"].kwota_poprzedni == Decimal("150.00")
    assert rzis["B.VI w tym"].kwota == Decimal("500.00")
    assert rzis["B.VI w tym"].kwota_poprzedni == Decimal("0")

    # Wiersz „w tym" stoi za swoją pozycją nadrzędną.
    kolejnosc = [w.pozycja for w in sprawozdanie.rzis]
    assert kolejnosc.index("B.V w tym") == kolejnosc.index("B.V") + 1
    assert kolejnosc.index("B.VI w tym") == kolejnosc.index("B.VI") + 1

    # Wynik netto: 2027 −3 530 zł (300 + 2000 + 500 + 730 w B.VI), rok
    # poprzedni −1 550 zł (1 000 przychodu minus 2 550 kosztów).
    assert sprawozdanie.wynik_netto == Decimal("-3530.00")
    assert sprawozdanie.wynik_z_sald == Decimal("-3530.00")
    assert sprawozdanie.kontrole_poprzedniego is not None
    assert sprawozdanie.kontrole_poprzedniego.wynik_netto == Decimal("-1550.00")
    sprawozdanie.sprawdz()


def test_pozycja_zerowa_w_obu_latach_znika_a_w_jednym_zostaje(spolka, tmp_path: Path) -> None:
    """Art. 50 ust. 3: znika tylko pozycja zerowa w obu kolumnach.

    A.I (przychody netto) ma 0 zł w 2027, ale 1 000 zł w 2026, więc
    zostaje. B.II (zużycie materiałów) jest zerem w obu latach, więc go
    nie ma.
    """
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    rzis = _rzis(sprawozdanie)

    assert "B.II" not in rzis
    assert rzis["A.I"].kwota == Decimal("0")
    assert rzis["A.I"].kwota_poprzedni == Decimal("1000.00")
    assert rzis["B.III"].kwota == Decimal("0")
    assert rzis["B.III"].kwota_poprzedni == Decimal("400.00")


def test_pierwszy_okres_ksiag_nie_ma_roku_poprzedniego(spolka, tmp_path: Path) -> None:
    """Pierwszy okres nie ma roku porównawczego: kolumny nie ma (None),
    a zero w jedynym roku znika."""
    conn, okres_2026, _ = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)

    assert sprawozdanie.okres_poprzedni is None
    assert sprawozdanie.kontrole_poprzedniego is None
    assert all(w.kwota_poprzedni is None for w in sprawozdanie.rzis)
    assert all(w.kwota_poprzedni is None for w in sprawozdanie.pasywa)
    assert all(w.kwota != 0 for w in sprawozdanie.rzis)


def test_otwarta_zaliczka_wchodzi_do_pasywow_b_iii(tmp_path: Path) -> None:
    """Zaliczka otrzymana na dostawę (konto 201, saldo Ma) idzie do pasywów B.III.

    Ręcznie: rok 2026 jak w scenariuszu u góry, plus zaliczka 615 zł z 15.12.2026 (Wn 130 / Ma 201),
    dostawa jeszcze nie była. Pasywa B.III 2026: VAT należny 221 = 230 zł, zobowiązania wobec dostawców
    210 = 492 zł, zaliczka 201 = 615 zł, razem 1 337 zł. Przed poprawką sprawozdanie odmawiało
    `ksiegi.sprawozdanie_niepelne`, bo konto 201 nie miało żadnej pozycji w mapowaniu."""
    conn, kontekst, okres_2026, _ = _zaloz(tmp_path, "405.EMER")
    try:
        _ksieguj_2026(conn, kontekst)
        _dekret(conn, kontekst, date(2026, 12, 15), "Zaliczka otrzymana 2026", [
            ("130", "Wn", "615.00"), ("201", "Ma", "615.00"),
        ])
        uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
        sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2026)
    finally:
        conn.close()

    pasywa = {w.pozycja: w for w in sprawozdanie.pasywa}
    assert pasywa["B.III"].kwota == Decimal("1337.00")
    sprawozdanie.sprawdz()


def test_konto_405_bez_analityki_emerytalnej_jest_odmowa(tmp_path: Path) -> None:
    """Kwota na koncie 405 bez wskazanej analityki nie ma gdzie trafić w
    wierszu „w tym", więc sprawozdanie odmawia zamiast wpisać zero."""
    conn, kontekst, okres_2026, okres_2027 = _zaloz(tmp_path, None)
    _ksieguj_2026(conn, kontekst)
    uslugi_ksiegi.zamknij_okres(conn, kontekst=kontekst, okres_id=okres_2026)
    _ksieguj_2027(conn, kontekst, z_emerytalnym=False)

    with pytest.raises(KsiegiError) as blad:
        uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    assert blad.value.kod == "ksiegi.brak_analityki_emerytalnej"
    assert "405" in str(blad.value)
    conn.close()


def test_wskazanie_analityki_jest_zapisane_w_polityce(spolka) -> None:
    conn, _, _ = spolka
    polityka = ksiegi_polityka.obowiazujaca(conn, _KONIEC_2027)
    assert polityka.konto_emerytalne == "405.EMER"


@pytest.mark.parametrize("zle", ["405", "404.EMER", "405."])
def test_konto_emerytalne_musi_byc_analityka_405(tmp_path: Path, zle: str) -> None:
    """Samo konto 405 albo cudze konto nie wskazuje części emerytalnej."""
    conn, kontekst, _, _ = _zaloz(tmp_path, None)
    with pytest.raises(ValueError):
        uslugi_ksiegi.ustal_polityke_rachunkowosci(
            conn,
            kontekst=kontekst,
            obowiazuje_od=date(2027, 7, 1),
            uchwala_data=date(2027, 6, 20),
            uchwala_oznaczenie="Uchwała nr 2/2027",
            zalacznik_sprawozdania="5",
            wariant_rzis="porownawczy",
            odroczony_podatek="pominiety",
            amortyzacja_bilansowa="wlasna",
            prog_istotnosci_rmk=Decimal("500.00"),
            leasing="podatkowy",
            rachunek_przeplywow="pominiety",
            konto_emerytalne=zle,
        )
    conn.close()


def test_csv_ma_kolumne_roku_poprzedniego(spolka, tmp_path: Path) -> None:
    """Wydruk CSV niesie rok poprzedni obok roku bieżącego, a brak roku
    poprzedniego to pusta komórka, nie zero."""
    conn, _, okres_2027 = spolka
    sprawozdanie = uslugi_ksiegi.sprawozdanie(cfg_spolki(tmp_path), conn, okres_id=okres_2027)
    wiersze = list(csv.reader(io.StringIO(
        ksiegi_eksport.sprawozdanie_csv(sprawozdanie).decode("utf-8")
    )))

    assert wiersze[0] == ["czesc", "pozycja", "tytul", "kwota", "kwota_poprzedni"]
    wym = next(w for w in wiersze if w[0] == "rzis" and w[1] == "B.V w tym")
    assert wym[3:] == ["300.00", "0.00"]
    wynik = next(w for w in wiersze if w[0] == "rzis" and w[1] == "WYNIK")
    assert wynik[3:] == ["-3530.00", "-1550.00"]
